import { useEffect, useMemo, useState } from 'react';
import { useForm, type Resolver } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { ApiError, apiFetch } from '@/lib/api';
import {
  isPasskeySupported,
  normalizeWebAuthnError,
  prepareRequestOptions,
  serializeAuthenticationCredential,
} from '@/lib/passkeys';
import {
  authActionResponseSchema,
  createRegisterFormSchema,
  forgotFormSchema,
  loginFormSchema,
  parseWithSchema,
  passkeyOptionsResponseSchema,
  resendVerificationFormSchema,
  resetFormSchema,
  type ResendVerificationFormValues,
} from '@/lib/schemas';
import type { AuthActionResponse, ThemeMode } from '@/types/api';
import { BrandIcon, MoonIcon, SunIcon } from '@/components/ui';
import '@/styles/auth.scss';

export type AuthMode = 'login' | 'register' | 'forgot' | 'reset';

interface AuthPageProps {
  allowRegistration: boolean;
  inviteRequired: boolean;
  theme: ThemeMode;
  onToggleTheme: () => void;
  onAuthenticated: () => Promise<void>;
}

interface AuthMainValues {
  username: string;
  email: string;
  password: string;
  confirmPassword: string;
  inviteCode: string;
}

function getSafeNextUrl(): string {
  const params = new URLSearchParams(window.location.search);
  const raw = params.get('next') || '/';
  if (
    raw.startsWith('/') &&
    !raw.startsWith('//') &&
    !raw.startsWith('/login') &&
    !raw.startsWith('/register') &&
    !raw.startsWith('/reset-password')
  ) {
    return raw;
  }
  return '/';
}

function getInitialMode(allowRegistration: boolean): AuthMode {
  const path = window.location.pathname;
  if (path.startsWith('/reset-password')) return 'reset';
  if (path.startsWith('/register') && allowRegistration) return 'register';
  return 'login';
}

async function postJsonWithStatus(
  path: string,
  body?: unknown,
): Promise<{ ok: boolean; status: number; data: AuthActionResponse | null }> {
  const resp = await fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      Accept: 'application/json',
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });

  let data: AuthActionResponse | null;
  try {
    const raw: unknown = await resp.json();
    data = parseWithSchema(authActionResponseSchema, raw, 'Unexpected server response.');
  } catch (err) {
    if (resp.ok && err instanceof Error) {
      throw err;
    }
    data = null;
  }

  return { ok: resp.ok, status: resp.status, data };
}

export default function AuthPage({
  allowRegistration,
  inviteRequired,
  theme,
  onToggleTheme,
  onAuthenticated,
}: AuthPageProps) {
  const initialParams = useMemo(() => new URLSearchParams(window.location.search), []);
  const [mode, setMode] = useState<AuthMode>(() => getInitialMode(allowRegistration));
  const [resetToken, setResetToken] = useState<string>(() => initialParams.get('token') || '');
  const [showPassword, setShowPassword] = useState(false);

  const [loading, setLoading] = useState(false);
  const [passkeyLoading, setPasskeyLoading] = useState(false);
  const [error, setError] = useState<string>(() => {
    if (initialParams.get('verify_error') === '1') {
      return 'Verification link is invalid or has expired. Please request a new one.';
    }
    if (window.location.pathname.startsWith('/reset-password') && !initialParams.get('token')) {
      return 'Password reset link is missing or invalid.';
    }
    return '';
  });
  const [verifiedBanner, setVerifiedBanner] = useState<boolean>(
    () => initialParams.get('verified') === '1',
  );
  const [verificationSentEmail, setVerificationSentEmail] = useState('');
  const [showResend, setShowResend] = useState<boolean>(
    () => initialParams.get('verify_error') === '1',
  );
  const [resendLoading, setResendLoading] = useState(false);
  const [statusMessage, setStatusMessage] = useState('');

  const mainSchema = useMemo(() => {
    if (mode === 'register') return createRegisterFormSchema(inviteRequired);
    if (mode === 'forgot') return forgotFormSchema;
    if (mode === 'reset') return resetFormSchema;
    return loginFormSchema;
  }, [mode, inviteRequired]);

  const {
    register,
    handleSubmit,
    clearErrors,
    setValue,
    watch,
    formState: { errors },
  } = useForm<AuthMainValues>({
    resolver: zodResolver(mainSchema as unknown as Parameters<typeof zodResolver>[0]) as unknown as Resolver<AuthMainValues>,
    defaultValues: {
      username: '',
      email: '',
      password: '',
      confirmPassword: '',
      inviteCode: '',
    },
  });

  const {
    register: registerResend,
    handleSubmit: handleResendFormSubmit,
    setValue: setResendValue,
    clearErrors: clearResendErrors,
    formState: { errors: resendErrors },
  } = useForm<ResendVerificationFormValues>({
    resolver: zodResolver(resendVerificationFormSchema),
    defaultValues: { email: '' },
  });

  const inviteCodeValue = watch('inviteCode');
  const passkeySupported = isPasskeySupported();
  const hostLabel = typeof window !== 'undefined' && window.location.hostname ? window.location.hostname : 'Session';

  useEffect(() => {
    if (!allowRegistration && mode === 'register') {
      setMode('login');
    }
  }, [allowRegistration, mode]);

  const switchMode = (nextMode: AuthMode, keepStatus = false) => {
    if (nextMode === 'register' && !allowRegistration) return;
    setMode(nextMode);
    clearErrors();
    clearResendErrors();
    setError('');
    setVerifiedBanner(false);
    setVerificationSentEmail('');
    setShowResend(false);
    if (!keepStatus) setStatusMessage('');
    setShowPassword(false);
  };

  const completeSignIn = async () => {
    await onAuthenticated();
    window.location.assign(getSafeNextUrl());
  };

  const handleResendVerification = handleResendFormSubmit(
    async ({ email }) => {
      if (resendLoading) return;
      const targetEmail = (email || verificationSentEmail).trim();

      setResendLoading(true);
      setStatusMessage('');
      try {
        const raw = await apiFetch<unknown>('/api/auth/resend-verification', {
          method: 'POST',
          body: JSON.stringify({ email: targetEmail }),
        });
        const res = parseWithSchema(
          authActionResponseSchema,
          raw,
          'Unexpected resend verification response.',
        );
        setError('');
        setStatusMessage(res.message || 'Verification email sent. Please check your inbox.');
      } catch (err) {
        setError(
          err instanceof ApiError || err instanceof Error
            ? err.message
            : 'Could not resend verification email right now.',
        );
      } finally {
        setResendLoading(false);
      }
    },
    () => {
      setError('');
    },
  );

  const handlePasskeyLogin = async () => {
    if (!passkeySupported || passkeyLoading || loading) return;
    setPasskeyLoading(true);
    setError('');
    setVerifiedBanner(false);
    setShowResend(false);
    setStatusMessage('');

    try {
      const rawOpt = await apiFetch<unknown>('/api/auth/passkeys/login/options', {
        method: 'POST',
      });
      const optData = parseWithSchema(
        passkeyOptionsResponseSchema,
        rawOpt,
        'Unexpected passkey options response.',
      );

      const credential = await navigator.credentials.get({
        publicKey: prepareRequestOptions(optData.options),
      });

      if (!credential || !(credential instanceof PublicKeyCredential)) {
        setError('No passkey credential selected.');
        return;
      }

      const { ok, status, data } = await postJsonWithStatus('/api/auth/passkeys/login/verify', {
        challenge_id: optData.challenge_id,
        credential: serializeAuthenticationCredential(credential),
      });

      if (ok) {
        await completeSignIn();
        return;
      }

      if (status === 403 && data?.code === 'EMAIL_UNVERIFIED') {
        setShowResend(true);
        setError('Email not verified. Check your inbox or resend the verification email.');
        return;
      }

      setError(data?.detail || 'Passkey sign-in failed.');
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else if (err instanceof Error && err.message.startsWith('Unexpected ')) {
        setError(err.message);
      } else {
        setError(normalizeWebAuthnError(err));
      }
    } finally {
      setPasskeyLoading(false);
    }
  };

  const onSubmit = handleSubmit(
    async (values) => {
    if (loading) return;

    setLoading(true);
    setError('');
    setVerifiedBanner(false);
    setVerificationSentEmail('');
    setShowResend(false);
    setStatusMessage('');

    try {
      if (mode === 'forgot') {
        const trimmedEmail = values.email.trim();
        const raw = await apiFetch<unknown>('/api/auth/forgot-password', {
          method: 'POST',
          body: JSON.stringify({ email: trimmedEmail }),
        });
        const res = parseWithSchema(
          authActionResponseSchema,
          raw,
          'Unexpected password reset response.',
        );
        setStatusMessage(
          res.message || 'If an account matches that email, a password reset link has been sent.',
        );
        return;
      }

      if (mode === 'reset') {
        if (!resetToken) {
          setError('Password reset link is missing or invalid.');
          return;
        }
        const raw = await apiFetch<unknown>('/api/auth/reset-password', {
          method: 'POST',
          body: JSON.stringify({ token: resetToken, new_password: values.password }),
        });
        const res = parseWithSchema(
          authActionResponseSchema,
          raw,
          'Unexpected password reset response.',
        );
        setValue('password', '');
        setValue('confirmPassword', '');
        setResetToken('');
        setStatusMessage(res.message || 'Password reset successfully. Please sign in.');
        switchMode('login', true);
        if (window.location.pathname.startsWith('/reset-password')) {
          window.history.replaceState({}, '', '/login');
        }
        return;
      }

      if (mode === 'register') {
        const payload = {
          username: values.username.trim(),
          password: values.password,
          email: values.email.trim(),
          invite_code: (values.inviteCode || '').trim(),
        };
        const raw = await apiFetch<unknown>('/api/auth/register', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        const res = parseWithSchema(
          authActionResponseSchema,
          raw,
          'Unexpected registration response.',
        );
        if (res.status === 'verification_sent') {
          const sentTo = res.email || payload.email;
          setVerificationSentEmail(sentTo);
          setResendValue('email', sentTo);
          setValue('password', '');
          return;
        }
        await completeSignIn();
        return;
      }

      // mode === 'login'
      const { ok, status, data } = await postJsonWithStatus('/api/auth/login', {
        username: values.username.trim(),
        password: values.password,
      });

      if (ok) {
        await completeSignIn();
        return;
      }

      if (status === 403 && data?.code === 'EMAIL_UNVERIFIED') {
        setShowResend(true);
        const fallbackEmail = values.username.includes('@')
          ? values.username.trim()
          : (values.email ?? '').trim();
        if (fallbackEmail) setResendValue('email', fallbackEmail);
        setError('Email not verified. Check your inbox or resend the verification email.');
        return;
      }

      setError(data?.detail || 'Authentication failed. Please check your credentials.');
    } catch (err) {
      setError(
        err instanceof ApiError || err instanceof Error
          ? err.message
          : 'Network error connecting to authentication service.',
      );
    } finally {
      setLoading(false);
    }
  },
  () => {
    setError('');
  });

  const fieldError =
    errors.username?.message ||
    errors.email?.message ||
    errors.password?.message ||
    errors.confirmPassword?.message ||
    errors.inviteCode?.message ||
    resendErrors.email?.message ||
    '';
  const displayError = error || fieldError;

  const heading =
    mode === 'register'
      ? 'Create an account'
      : mode === 'forgot'
        ? 'Reset your password'
        : mode === 'reset'
          ? 'Choose a new password'
          : 'Sign in to Booth';

  const subtitle =
    mode === 'register'
      ? 'You will need an approved email address.'
      : mode === 'forgot'
        ? 'We will email you a link. It works for 30 minutes.'
        : mode === 'reset'
          ? 'At least 8 characters.'
          : 'Your private cinema hub for discovery, grabbing, and direct streaming.';

  const submitLabel = loading
    ? 'Submitting…'
    : mode === 'register'
      ? 'Create account'
      : mode === 'forgot'
        ? 'Send reset link'
        : mode === 'reset'
          ? 'Update password'
          : 'Sign in';

  return (
    <div className="auth-page">
      <header className="auth-topbar">
        <a href="/" className="bp-brand auth-brand">
          <span className="bp-topbar-logo" aria-hidden="true">
            <BrandIcon />
          </span>
          <span>Booth</span>
        </a>

        <div className="auth-topbar-right">
          <span className="auth-host-pill" title={hostLabel}>
            <span className="auth-host-dot" aria-hidden="true" />
            <span className="auth-host-text">{hostLabel}</span>
          </span>
          <button
            type="button"
            onClick={onToggleTheme}
            className="bp-icon-btn auth-theme-btn"
            aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
            title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
          >
            {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
          </button>
        </div>
      </header>

      <main className="auth-main">
        <div className="auth-card">
          <header className="auth-header">
            <h1 className="auth-title">{heading}</h1>
            <p className="auth-subtitle">{subtitle}</p>
          </header>

          {allowRegistration && (mode === 'login' || mode === 'register') && (
            <div className="bp-segmented auth-mode-tabs" role="tablist" aria-label="Authentication mode">
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'login'}
                className={`bp-seg-btn ${mode === 'login' ? 'is-active' : ''}`}
                onClick={() => switchMode('login')}
              >
                Sign in
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'register'}
                className={`bp-seg-btn ${mode === 'register' ? 'is-active' : ''}`}
                onClick={() => switchMode('register')}
              >
                Register
              </button>
            </div>
          )}

          {verifiedBanner && (
            <div className="bp-alert auth-alert-ok" role="status">
              Email verified. You can sign in now.
            </div>
          )}

          {verificationSentEmail && (
            <div className="bp-alert auth-alert-ok" role="status">
              Verification link sent to <strong>{verificationSentEmail}</strong>. Check your inbox before signing in.
            </div>
          )}

          {statusMessage && (
            <div className="bp-alert auth-alert-ok" role="status">
              {statusMessage}
            </div>
          )}

          {displayError && (
            <div className="bp-alert" role="alert">
              {displayError}
            </div>
          )}

          <form onSubmit={onSubmit} className="auth-form" noValidate>
            {(mode === 'login' || mode === 'register') && (
              <div className="auth-field">
                <label htmlFor="auth-username" className="bp-kicker">
                  Username
                </label>
                <input
                  id="auth-username"
                  type="text"
                  className="bp-input auth-input"
                  autoComplete="username"
                  {...register('username')}
                />
              </div>
            )}

            {(mode === 'register' || mode === 'forgot') && (
              <div className="auth-field">
                <label htmlFor="auth-email" className="bp-kicker">
                  Email
                </label>
                <input
                  id="auth-email"
                  type="email"
                  className="bp-input auth-input"
                  autoComplete="email"
                  {...register('email')}
                />
              </div>
            )}

            {(mode === 'login' || mode === 'register' || mode === 'reset') && (
              <div className="auth-field">
                <div className="auth-field-head">
                  <label htmlFor="auth-password" className="bp-kicker">
                    {mode === 'reset' ? 'New password' : 'Password'}
                  </label>
                  <button
                    type="button"
                    className="auth-toggle-pw"
                    onClick={() => setShowPassword((prev) => !prev)}
                  >
                    {showPassword ? 'Hide' : 'Show'}
                  </button>
                </div>
                <input
                  id="auth-password"
                  type={showPassword ? 'text' : 'password'}
                  className="bp-input auth-input"
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  {...register('password')}
                />
              </div>
            )}

            {mode === 'reset' && (
              <div className="auth-field">
                <label htmlFor="auth-confirm-password" className="bp-kicker">
                  Confirm password
                </label>
                <input
                  id="auth-confirm-password"
                  type={showPassword ? 'text' : 'password'}
                  className="bp-input auth-input"
                  autoComplete="new-password"
                  {...register('confirmPassword')}
                />
              </div>
            )}

            {mode === 'register' && (inviteRequired || inviteCodeValue.length > 0) && (
              <div className="auth-field">
                <label htmlFor="auth-invite" className="bp-kicker">
                  Invite code{inviteRequired ? '' : ' (optional)'}
                </label>
                <input
                  id="auth-invite"
                  type="text"
                  className="bp-input auth-input"
                  {...register('inviteCode')}
                />
              </div>
            )}

            <div className="auth-actions">
              <button
                type="submit"
                disabled={loading || passkeyLoading}
                className="bp-pill bp-pill-solid auth-btn-full auth-btn-primary"
              >
                {submitLabel}
              </button>

              {mode === 'login' && passkeySupported && (
                <button
                  type="button"
                  disabled={passkeyLoading || loading}
                  onClick={handlePasskeyLogin}
                  className="bp-pill bp-pill-ghost auth-btn-full"
                >
                  {passkeyLoading ? 'Waiting for passkey…' : 'Sign in with passkey'}
                </button>
              )}
            </div>
          </form>

          <div className="auth-forgot-wrap">
            {mode === 'login' ? (
              <button
                type="button"
                className="auth-accent-link"
                onClick={() => switchMode('forgot')}
              >
                Forgot password?
              </button>
            ) : (
              <button
                type="button"
                className="auth-accent-link"
                onClick={() => switchMode('login')}
              >
                Back to sign in
              </button>
            )}
          </div>

          {(showResend || Boolean(verificationSentEmail)) && (
            <form onSubmit={handleResendVerification} className="auth-resend" noValidate>
              <label htmlFor="auth-resend-email" className="bp-kicker">
                Resend verification email
              </label>
              <input
                id="auth-resend-email"
                type="email"
                className="bp-input auth-input"
                placeholder="you@example.com"
                {...registerResend('email')}
              />
              <button
                type="submit"
                disabled={resendLoading}
                className="bp-pill bp-pill-ghost auth-btn-full"
              >
                {resendLoading ? 'Sending…' : 'Resend verification'}
              </button>
            </form>
          )}
          <footer className="auth-card-footer">
            <span>Private session</span>
            <a href="/" className="auth-footer-link">
              Home
            </a>
          </footer>
        </div>
      </main>
    </div>
  );
}

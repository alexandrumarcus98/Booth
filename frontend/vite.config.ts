import { fileURLToPath, URL } from 'node:url';
import { defineConfig, type Plugin, type PluginOption } from 'vite';
import react from '@vitejs/plugin-react';
import checker from 'vite-plugin-checker';
import { visualizer } from 'rollup-plugin-visualizer';

// Vite injects the entry <script> before the CSS <link>. Put stylesheets first so
// they're applied before the app starts measuring layout (Firefox otherwise warns
// "Layout was forced before the page was fully loaded" and can flash unstyled).
function stylesBeforeScripts(): Plugin {
  return {
    name: 'muuvies-styles-before-scripts',
    enforce: 'post',
    transformIndexHtml: {
      order: 'post',
      handler(html) {
        const links = html.match(/<link rel="stylesheet"[^>]*>\s*/g) ?? [];
        if (!links.length) return html;
        let out = html;
        for (const l of links) out = out.replace(l, '');
        return out.replace(/(\s*)<script type="module"/, `$1${links.join('').trim()}$1<script type="module"`);
      },
    },
  };
}

export default defineConfig(({ command }) => {
  const plugins: PluginOption[] = [react(), stylesBeforeScripts()];

  if (command === 'serve') {
    plugins.push(
      checker({
        typescript: true,
        eslint: {
          lintCommand: 'eslint "./src/**/*.{ts,tsx}"',
          useFlatConfig: true,
        },
        enableBuild: false,
      }),
    );
  }

  if (process.env.ANALYZE === '1') {
    plugins.push(
      visualizer({
        filename: 'stats.html',
        gzipSize: true,
        brotliSize: true,
        open: false,
      }),
    );
  }

  return {
    plugins,
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  css: {
    preprocessorOptions: {
      scss: {
        loadPaths: [fileURLToPath(new URL('./src/styles', import.meta.url))],
      },
    },
  },
  base: '/static/app/',
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/static/fonts': 'http://127.0.0.1:8000',
      '/static/media': 'http://127.0.0.1:8000',
    },
  },
  build: {
    outDir: '../backend/static/app',
    emptyOutDir: true,
    target: 'es2022',
    cssCodeSplit: true,
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id) && !id.includes('@gsap')) {
            return 'react-vendor';
          }
          if (/[\\/]node_modules[\\/](@reduxjs\/toolkit|react-redux|redux|reselect|immer)[\\/]/.test(id)) {
            return 'state-vendor';
          }
          if (/[\\/]node_modules[\\/]three[\\/]/.test(id)) {
            return 'three-vendor';
          }
        },
      },
    },
  },
  };
});

import { configureStore } from '@reduxjs/toolkit';
import { muuviesApi } from './api';
import authReducer from './authSlice';
import lookReducer from './lookSlice';
import themeReducer from './themeSlice';
import vaultReducer from './vaultSlice';

export const store = configureStore({
  reducer: {
    [muuviesApi.reducerPath]: muuviesApi.reducer,
    auth: authReducer,
    look: lookReducer,
    theme: themeReducer,
    vault: vaultReducer,
  },
  middleware: (getDefaultMiddleware) => getDefaultMiddleware().concat(muuviesApi.middleware),
});

export type RootState = ReturnType<typeof store.getState>;
export type AppDispatch = typeof store.dispatch;

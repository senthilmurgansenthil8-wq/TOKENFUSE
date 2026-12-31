import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { applyThemeToDocument } from './utils/theme';
import App from './App';
import './index.css';

// Restore GitHub Pages 404.html SPA redirect before React Router mounts
try {
  const redirectPath = sessionStorage.getItem('tf_spa_redirect');
  if (redirectPath) {
    sessionStorage.removeItem('tf_spa_redirect');
    window.history.replaceState(null, '', redirectPath);
  }
} catch {
  // Ignore storage access errors
}

// Synchronously restore persisted theme before first React render
try {
  const raw = localStorage.getItem('tokenfuse.preferences.v1');
  const parsed = raw ? (JSON.parse(raw) as { accentTheme?: string }) : null;
  applyThemeToDocument(parsed?.accentTheme);
} catch {
  applyThemeToDocument('dual');
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter basename={import.meta.env.BASE_URL}>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);

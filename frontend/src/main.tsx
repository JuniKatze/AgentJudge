import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DashProvider } from './lib/dash'
import { Toaster } from './lib/toast'
import App from './App'
import './index.css'

const queryClient = new QueryClient()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <DashProvider>
        <BrowserRouter>
          <App />
          <Toaster />
        </BrowserRouter>
      </DashProvider>
    </QueryClientProvider>
  </StrictMode>,
)

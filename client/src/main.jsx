import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import AppErrorBoundary from './components/AppErrorBoundary.jsx'
import { installGlobalErrorListeners } from './utils/clientErrorReporter'
import './index.css'
import { reloadOnceForChunkError } from './utils/lazyWithRetry'

installGlobalErrorListeners();

window.addEventListener('vite:preloadError', (event) => {
    if (reloadOnceForChunkError()) {
        event.preventDefault();
    }
});

ReactDOM.createRoot(document.getElementById('root')).render(
    <React.StrictMode>
        <AppErrorBoundary>
            <App />
        </AppErrorBoundary>
    </React.StrictMode>,
)

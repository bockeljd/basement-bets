import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import './index.css'
import { reloadOnceForChunkError } from './utils/lazyWithRetry'

window.addEventListener('vite:preloadError', (event) => {
    if (reloadOnceForChunkError()) {
        event.preventDefault();
    }
});

ReactDOM.createRoot(document.getElementById('root')).render(
    <React.StrictMode>
        <App />
    </React.StrictMode>,
)

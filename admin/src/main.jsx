import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { AuthProvider } from './auth.jsx'
import { WarehouseProvider } from './warehouse.jsx'
import PreferencesProvider from './prefs/PreferencesProvider.jsx'
import AreaCatalogGate from './components/AreaCatalogGate.jsx'
import App from './App.jsx'
import './App.css'
import { applyTheme } from './utils/theme.js'

applyTheme()

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <AreaCatalogGate>
          <PreferencesProvider>
            <WarehouseProvider>
              <App />
            </WarehouseProvider>
          </PreferencesProvider>
        </AreaCatalogGate>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>
)

import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, RequireAuth } from "./components/AuthContext";
import { Shell } from "./components/Shell";
import { AddConnectorWizardPage } from "./pages/AddConnectorWizardPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { AuditPage } from "./pages/AuditPage";
import { CapabilitiesPage } from "./pages/CapabilitiesPage";
import { ConnectorOverviewPage } from "./pages/ConnectorOverviewPage";
import { DashboardPage } from "./pages/DashboardPage";
import { EstatePage } from "./pages/EstatePage";
import { LoginPage } from "./pages/LoginPage";
import { OperationsPage } from "./pages/OperationsPage";
import { SettingsAccessPage } from "./pages/SettingsAccessPage";

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route
            element={
              <RequireAuth>
                <Shell />
              </RequireAuth>
            }
          >
            <Route index element={<DashboardPage />} />
            <Route path="connectors" element={<EstatePage />} />
            <Route
              path="connectors/slack"
              element={<Navigate to="/connectors/slack/connect" replace />}
            />
            <Route
              path="connectors/slack/connect"
              element={<AddConnectorWizardPage />}
            />
            <Route path="connectors/new" element={<AddConnectorWizardPage />} />
            <Route
              path="connectors/slack/:target"
              element={<ConnectorOverviewPage />}
            />
            <Route
              path="connectors/slack/:target/:tab"
              element={<ConnectorOverviewPage />}
            />
            <Route path="capabilities" element={<CapabilitiesPage />} />
            <Route path="approvals" element={<ApprovalsPage />} />
            <Route path="operations" element={<OperationsPage />} />
            <Route path="audit" element={<AuditPage />} />
            <Route path="settings/access" element={<SettingsAccessPage />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}

export default App;

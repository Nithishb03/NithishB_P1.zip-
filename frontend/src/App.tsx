import React from 'react';
import { ToastContainer } from './components/ToastContainer';
import { DashboardProvider, useDashboardStore } from './hooks/useDashboardStore';
import { DashboardLayout } from './layouts/DashboardLayout';
import { AllocationPage } from './pages/AllocationPage';
import { HealthPage } from './pages/HealthPage';
import { InventoryPage } from './pages/InventoryPage';
import { OrdersPage } from './pages/OrdersPage';
import { OverviewPage } from './pages/OverviewPage';
import { PaymentsPage } from './pages/PaymentsPage';
import { ReservationsPage } from './pages/ReservationsPage';

const DashboardShell: React.FC = () => {
  const { activePage, toasts, dismissToast } = useDashboardStore();

  const renderPage = () => {
    switch (activePage) {
      case 'overview':
        return <OverviewPage />;
      case 'inventory':
        return <InventoryPage />;
      case 'reservations':
        return <ReservationsPage />;
      case 'orders':
        return <OrdersPage />;
      case 'allocation':
        return <AllocationPage />;
      case 'payments':
        return <PaymentsPage />;
      case 'health':
        return <HealthPage />;
      default:
        return <OverviewPage />;
    }
  };

  return (
    <>
      <DashboardLayout>{renderPage()}</DashboardLayout>
      <ToastContainer toasts={toasts} onDismiss={dismissToast} />
    </>
  );
};

export function App() {
  return (
    <DashboardProvider>
      <DashboardShell />
    </DashboardProvider>
  );
}

export default App;

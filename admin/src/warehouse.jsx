import { createContext, useContext, useState, useEffect } from 'react';
import { api } from './api.js';
import { useAuth } from './auth.jsx';

const WarehouseContext = createContext(null);

export function WarehouseProvider({ children }) {
  const { user } = useAuth();
  const [warehouses, setWarehouses] = useState([]);

  const [version, setVersion] = useState(0);
  const [warehouseId, setWarehouseIdState] = useState(() => {
    const saved = sessionStorage.getItem('sea_warehouse_id');
    return saved ? Number(saved) : null;
  });

  useEffect(() => {
    if (!user) return;

    api.get('/sea/locais', { silentPermissionDenied: true }).then(async (res) => {
      if (!res?.ok) return;
      const data = await res.json();
      const list = data.warehouses || [];
      setWarehouses(list);

      if (list.length > 0) {
        const saved = sessionStorage.getItem('sea_warehouse_id');
        const savedId = saved ? Number(saved) : null;
        const exists = list.some((w) => (w.warehouse_id || w.id) === savedId);
        if (!exists) {
          const firstId = list[0].warehouse_id || list[0].id;
          setWarehouseIdState(firstId);
          sessionStorage.setItem('sea_warehouse_id', String(firstId));
        }
      }
    });
  }, [user, version]);

  function setWarehouseId(id) {
    setWarehouseIdState(id);
    sessionStorage.setItem('sea_warehouse_id', String(id));
  }

  const warehouse = warehouses.find((w) => (w.warehouse_id || w.id) === warehouseId) || null;

  return (
    <WarehouseContext.Provider value={{ warehouses, warehouseId, warehouse, setWarehouseId, reloadWarehouses: () => setVersion((n) => n + 1) }}>
      {children}
    </WarehouseContext.Provider>
  );
}

export function useWarehouse() {
  return useContext(WarehouseContext);
}

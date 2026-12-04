UPDATE warehouses SET warehouse_code = 'Recebimento', warehouse_name = 'Área de Recebimento'
WHERE warehouse_code = 'Expedição';

UPDATE bins SET bin_code = 'RECEBIMENTO', bin_barcode = 'RECEBIMENTO',
       description = 'Área de Recebimento (endereço único)'
WHERE bin_code = 'EXPEDICAO'
  AND warehouse_id = (SELECT warehouse_id FROM warehouses WHERE warehouse_code = 'Recebimento');

UPDATE zones SET zone_name = 'Área de Recebimento'
WHERE zone_name = 'Área da Expedição'
  AND warehouse_id = (SELECT warehouse_id FROM warehouses WHERE warehouse_code = 'Recebimento');

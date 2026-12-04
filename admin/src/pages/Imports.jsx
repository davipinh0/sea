import { useState, useRef } from 'react';
import { api } from '../api.js';
import { useAuth } from '../auth.jsx';
import { useWarehouse } from '../warehouse.jsx';
import PageHeader from '../components/PageHeader.jsx';
import { chunks, readSheet, withOccurrence } from '../utils/planilha.js';
import { isAreaWarehouse } from '../utils/sea.js';

export const CSV_TEMPLATES = {
  items: `sku,name,description,category,default_bin,weight,quantity,size_class,compat_group
MAT-600601,Parafuso allen M6x20 (cx 100),Fictício,Fixadores,,,,PEQUENO,FIXADORES
MAT-600602,Correia em V A-50,Fictício,Transmissão,,,,,TRANSMISSAO
MAT-600603,Filtro de ar industrial,Fictício,Filtros,,,,GRANDE,FILTROS`,
  'purchase-orders': `po_number,order_type,warehouse_id,vendor,sku,quantity,expected_date
OT-7100001,PM11,1,SAP (simulado),MAT-600601,20,2026-12-01
OT-7100001,PM11,1,SAP (simulado),MAT-600602,5,2026-12-01
OT-7100002,PM12,1,SAP (simulado),MAT-600603,2,2026-12-05`,
  bins: `bin_code,bin_barcode,zone,warehouse_id,aisle,level_num,bin_type,pick_sequence,putaway_sequence,capacity_units,size_class,description
D0,D0,PRAT,1,D,0,Pickable,40,40,,,Prateleira D nível 0
D1,D1,PRAT,1,D,1,Pickable,41,41,,,Prateleira D nível 1
D3,D3,PRAT,1,D,3,Pickable,43,43,,PEQUENO,Prateleira D nível 3 (peças pequenas)`,
  'sap-ordens': `order_number,order_type,description
2005113840,PM12,Manutenção corretiva (fictício)
2005113841,PM11,Manutenção preventiva (fictício)`,
  'sap-materiais': `material_code,description,uom,destino,tipo,Criticidade,Estoque Mínimo,Ponto de Reposição,MRP,STATUS,VLR Unit,Contrato,Item
74165325,Arame de solda (fictício),KG,Ordem,,,,,,,,,
74165326,Luva de proteção (fictício),PAR,Sala de EPI,EPI,NC,20,50,V1,VI,12.50,4600000001,10
74165327,Chave de torque (fictício),PC,Ferramentaria,Ferramenta,NC,1,2,ND,VI,350.00,4600000002,20`,
  'sap-reservas': `ot_number,reservation_number,requester_name,needed_date,order_number,material_code,quantity,uom,lot_number
1003329915,0285365145,Solicitante Fictício,2026-12-01,2005113840,74165325,54,KG,L2026-0457
1003329915,0285365145,Solicitante Fictício,2026-12-01,,74165326,10,PAR,L2026-0458`,
};

CSV_TEMPLATES['area-indice'] = `Material;Tipo;Descrição;Criticidade;Quantidade Real;Estoque Mínimo;Ponto de Reposição;UM;MRP;STATUS;VLR UNIT;VLR BRT;CONTRATO;ITEM
74000001;EPI;LUVA VAQUETA (FICTÍCIO);NC;10;5;8;PAR;V1;VI;R$ 12,82;R$ 102,56;-;-
74000002;EPI;ÓCULOS DE PROTEÇÃO (FICTÍCIO);NC;0;0;0;PC;ND;AN;R$ 34,35;R$ 0,00;-;-`;
CSV_TEMPLATES.funcionarios = `Matrícula;Funcionário;Coordenação;CC
90000001;Funcionário Fictício A;Equipe Fictícia A;90013
90000002;Funcionário Fictício B;Equipe Fictícia B;90014`;
CSV_TEMPLATES['area-entregas'] = `CÓDIGO;DESCRIÇÃO DO MATERIAL;QTD;MATRICULA;FUNCIONÁRIO;DATA;COORDENAÇÃO;CC;CUSTO UNITÁRIO;CUSTO BRUTO;OBS;RESP. FERRAMENTARIA
74000001;LUVA VAQUETA (FICTÍCIO);2;90000001;Funcionário Fictício A;27/11/2026;Equipe Fictícia A;90013;R$ 12,82;R$ 25,64;;Responsável Fictício`;

const SAP_IMPORTS = { 'sap-ordens': 'ordens', 'sap-materiais': 'materiais', 'sap-reservas': 'reservas' };

const ENTREGA_KEY_COLUMNS = [
  ['codigo', 'material', 'codigo do material'],
  ['qtd', 'quantidade', 'qtde'],
  ['matricula', 'matricula do funcionario'],
  ['data', 'data da entrega', 'data de saida', 'data de entrega'],
  ['obs', 'observacao', 'observacoes'],
  ['resp ferramentaria', 'responsavel', 'resp', 'entregue por'],
];
const AREA_IMPORTS = {
  'area-indice': { url: '/sea/area/importar/indice', area: true },
  'area-entregas': { url: '/sea/area/importar/entregas', area: true, occurrence: ENTREGA_KEY_COLUMNS },
  funcionarios: { url: '/sea/funcionarios/importar', area: false },
};
const CHUNK = 500;

function downloadTemplate(type) {
  const csv = CSV_TEMPLATES[type];
  if (!csv) return;
  const blob = new Blob([csv], { type: 'text/csv' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `import-${type}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

const IMPORT_TYPES = [
  { value: 'area-indice', label: 'Índice da área (planilha)', desc: 'A planilha do índice da Sala de EPI ou da Ferramentaria (selecione o local na barra superior): Material, Tipo, Descrição, Criticidade, Quantidade Real, Estoque Mínimo, Ponto de Reposição, UM, MRP, STATUS, VLR UNIT, CONTRATO e ITEM. Cada linha cadastra ou atualiza o material da área; célula vazia mantém o que está cadastrado. Com "Ajustar o saldo", a Quantidade Real vira o estoque guardado no local (só o administrador). VLR BRT é calculado pelo SEA.' },
  { value: 'funcionarios', label: 'Funcionários', desc: 'Matrícula, Funcionário, Coordenação e CC. A matrícula já cadastrada é atualizada. É o que a tela Registrar Saída usa para trazer o funcionário pela matrícula.' },
  { value: 'area-entregas', label: 'Entregas de EPI (histórico)', desc: 'A planilha "Entrega de EPI\'s" (selecione o local da área): Código, Descrição do material, Qtd, Matrícula, Funcionário, Data, Coordenação, CC, Custo unitário, Custo bruto, Obs e Resp. Ferramentaria. Entra no Histórico de saídas sem mexer no estoque e cadastra os funcionários. Os custos ficam como na planilha ("-" fica sem valor). O material que ainda não está em nenhum cadastro entra no cadastro da área, com a descrição e o custo unitário da planilha e o tipo EPI (Sala de EPI) ou Consumível (Ferramentaria), e aparece no Estoque; ajuste o tipo e os campos do índice em Cadastro de materiais. A mesma linha importada de novo é ignorada.' },
  { value: 'items', label: 'Materiais', desc: 'Código, descrição, categoria, classe de tamanho (PEQUENO/GRANDE) e grupo de compatibilidade.' },
  { value: 'bins', label: 'Endereços', desc: 'Endereços do SP12 com zona, prateleira, nível, capacidade (opcional) e classe de tamanho.' },
  { value: 'sap-ordens', label: 'Base SAP: ordens', desc: 'Ordens do SAP: número e tipo (PM11 ou PM12). Uma ordem já existente é atualizada.' },
  { value: 'sap-materiais', label: 'Base SAP: materiais', desc: 'Materiais do SAP: código, descrição, unidade (PC, KG, PAR) e destino (Ordem, Sala de EPI ou Ferramentaria). Fora de Ordem, informe o tipo (Sala de EPI: EPI, Insumo ou Consumível; Ferramentaria: Ferramenta, Insumo ou Consumível) e, se quiser, os campos do índice de estoque: Criticidade e STATUS (os códigos da planilha, como NC e VI), Estoque Mínimo, Ponto de Reposição, MRP, VLR Unit, Contrato e Item. Sem a coluna destino, o destino já cadastrado fica; célula vazia nos campos do índice mantém o valor cadastrado. Um material já existente é atualizado.' },
  { value: 'sap-reservas', label: 'Base SAP: OTs / reservas', desc: 'OTs / reservas abertas no SAP. Uma linha por material, com a ordem a que pertence, a quantidade, a unidade e o lote; linhas com o mesmo ot_number formam uma OT. Material da Sala de EPI ou da Ferramentaria fica sem ordem (a coluna é ignorada para ele). As ordens e os materiais precisam estar na base antes.' },
  { value: 'purchase-orders', label: 'Ordens', desc: 'Ordens PM11/PM12 com seus materiais e quantidades previstas. Uma linha por material; linhas com o mesmo número formam uma ordem. warehouse_id é o número do local (veja em Sistema > Configurações).' },
];

const IMPORT_GROUPS = [
  { label: 'Sala de EPI e Ferramentaria', types: ['area-indice', 'funcionarios', 'area-entregas'] },
  { label: 'Cadastros', types: ['items', 'bins'] },
  { label: 'Base do SAP', types: ['sap-ordens', 'sap-materiais', 'sap-reservas'] },
  { label: 'Ordens', types: ['purchase-orders'] },
];

async function sendInParts(url, records, extra, onProgress) {
  const total = { total: records.length, imported: 0, ignored: 0, duplicated: 0, skipped: 0, errors: [], reclassificados: [], saldos_ajustados: 0, funcionarios: 0, sem_nome: 0, materiais: 0 };
  let offset = 0;
  for (const part of chunks(records, CHUNK)) {
    onProgress?.(offset, records.length);
    const res = await api.post(url, { ...extra, records: part });
    if (!res?.ok) {
      const data = await res?.json().catch(() => ({}));
      return { ...total, error: `${data?.error || 'Falha na importação'} (a partir da linha ${offset + 1}; as anteriores já entraram).` };
    }
    const data = await res.json();
    for (const key of ['imported', 'ignored', 'duplicated', 'skipped', 'saldos_ajustados', 'funcionarios', 'sem_nome', 'materiais']) total[key] += data[key] || 0;

    total.errors.push(...(data.errors || []).map((e) => ({ ...e, row: e.linha ?? e.row + offset })));
    total.reclassificados.push(...(data.reclassificados || []));
    offset += part.length;
  }
  return total;
}

export default function Imports() {
  const { user } = useAuth();
  const { warehouseId, warehouse } = useWarehouse();
  const [importType, setImportType] = useState('items');
  const [importResult, setImportResult] = useState(null);
  const [importing, setImporting] = useState(false);
  const [progress, setProgress] = useState('');
  const [adjustStock, setAdjustStock] = useState(false);
  const fileRef = useRef(null);
  const areaImport = AREA_IMPORTS[importType];
  const needsArea = areaImport?.area && !isAreaWarehouse(warehouse);

  async function handleImport() {
    const file = fileRef.current?.files?.[0];
    if (!file || needsArea) return;
    setImportResult(null);
    setImporting(true);

    try {
      const rows = await readSheet(file);
      if (!Array.isArray(rows) || rows.length === 0) {
        setImportResult({ error: 'A planilha não tem linhas para importar.' });
      } else if (areaImport) {
        const records = areaImport.occurrence ? withOccurrence(rows, areaImport.occurrence) : rows;
        const extra = areaImport.area ? { warehouse_id: warehouseId, ...(importType === 'area-indice' && { ajustar_saldo: adjustStock }) } : {};
        setImportResult(await sendInParts(areaImport.url, records, extra,
          (done, all) => setProgress(`Enviando ${done + 1}–${Math.min(done + CHUNK, all)} de ${all}…`)));
      } else {
        const url = SAP_IMPORTS[importType] ? `/sea/sap/importar/${SAP_IMPORTS[importType]}` : `/admin/import/${importType}`;
        const res = await api.post(url, { records: rows });
        if (res?.ok) {
          setImportResult(await res.json());
        } else {
          const data = await res?.json();
          setImportResult({ error: data?.error || 'Falha na importação' });
        }
      }
    } catch {
      setImportResult({ error: 'Falha ao ler o arquivo. Salve a planilha como CSV (separado por ponto e vírgula ou vírgula) e tente de novo.' });
    }
    setProgress('');
    setImporting(false);
    fileRef.current.value = '';
  }

  const current = IMPORT_TYPES.find((t) => t.value === importType);
  const counts = importResult && !importResult.error ? [
    ['Importados', importResult.imported ?? 0, 'ok'],
    ['Já importadas antes (ignoradas)', importResult.duplicated],
    ['Linhas vazias ignoradas', importResult.ignored],
    ['Saldos ajustados', importResult.saldos_ajustados],
    ['Funcionários novos cadastrados', importResult.funcionarios],
    ['Materiais novos no cadastro da área', importResult.materiais],
    ['Entregas com matrícula sem nome na planilha (entraram assim)', importResult.sem_nome],
    ['Erros', importResult.errors?.length, 'error'],
  ].filter(([, value, kind]) => kind === 'ok' || value > 0) : [];

  return (
    <div>
      <PageHeader title="Importação de dados" />
      <p className="settings-note" style={{ marginBottom: 16 }}>
        Planilhas do Excel salvas em CSV (separado por ponto e vírgula ou vírgula). Escolha o tipo, baixe o modelo se precisar e envie o arquivo.
      </p>

      <div className="import-layout">
        <nav className="import-types" aria-label="Tipo de importação">
          {IMPORT_GROUPS.map((group) => (
            <div key={group.label} className="import-group">
              <div className="import-group-title">{group.label}</div>
              {group.types.map((value) => {
                const t = IMPORT_TYPES.find((x) => x.value === value);
                const active = importType === value;
                return (
                  <button
                    key={value} type="button" className={`import-type${active ? ' active' : ''}`} aria-pressed={active}
                    onClick={() => { setImportType(value); setImportResult(null); }}
                  >
                    {t.label}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>

        <section className="import-panel">
          <h3 className="import-panel-title">{current?.label}</h3>
          <p className="settings-note">{current?.desc}</p>
          {areaImport?.area && (
            needsArea
              ? <p className="form-error">Selecione a Sala de EPI ou a Ferramentaria na barra superior: a planilha entra no local selecionado.</p>
              : <p className="settings-note">Local: <strong>{warehouse?.warehouse_code} - {warehouse?.warehouse_name}</strong></p>
          )}
          {importType === 'area-indice' && user?.role === 'ADMIN' && (
            <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <input type="checkbox" checked={adjustStock} onChange={(e) => setAdjustStock(e.target.checked)} />
              Ajustar o saldo do local para a Quantidade Real da planilha (contagem)
            </label>
          )}

          <ol className="import-steps">
            <li>
              <span className="import-step-num">1</span>
              <span className="import-step-text">Baixe o modelo com as colunas certas</span>
              <button type="button" className="btn btn-sm" onClick={() => downloadTemplate(importType)}>Baixar modelo</button>
            </li>
            <li>
              <span className="import-step-num">2</span>
              <span className="import-step-text">Escolha a planilha</span>
              <input ref={fileRef} type="file" accept=".csv,.txt,.json" aria-label="Arquivo da planilha" />
            </li>
            <li>
              <span className="import-step-num">3</span>
              <span className="import-step-text">Envie</span>
              <button type="button" className="btn btn-primary" onClick={handleImport} disabled={importing || needsArea}>
                {importing ? 'Importando...' : 'Importar'}
              </button>
              {progress && <span className="settings-note" role="status">{progress}</span>}
            </li>
          </ol>
        </section>
      </div>

      {importResult && (
        <div className="settings-section import-results-section">
          <h3>Resultados</h3>
          <div className="import-results">
            {importResult.error ? (
              <div className="errors">{importResult.error}</div>
            ) : (
              <>
                <div className="import-counts">
                  {counts.map(([label, value, kind]) => (
                    <div key={label} className={`import-count${kind ? ` import-count-${kind}` : ''}`}>{label}: {value}</div>
                  ))}
                </div>
                {importResult.reclassificados?.length > 0 && (
                  <div className="settings-note">Passaram para esta área (estavam em outro cadastro): {importResult.reclassificados.join(', ')}</div>
                )}
                {importResult.errors?.length > 0 && (
                  <div className="errors import-errors">
                    <ul>
                      {importResult.errors.map((err, i) => (
                        <li key={i}>Linha {err.row}{err.material ? ` (${err.material})` : ''}: {err.error}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

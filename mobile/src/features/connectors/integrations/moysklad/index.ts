import type { ConnectorDefinition } from '../../types';
import { MOYSKLAD_NAME, MoySkladConnectorCard } from './components/MoySkladConnectorCard';

export { MoySkladPage } from './MoySkladPage';
export { MoySkladOrderPage } from './OrderPage';
export type { MoySkladOrder, MoySkladOrderDetail, MoySkladStockItem } from './moysklad.api';

/** МойСклад's entry in the connectors registry. */
export const moyskladConnector: ConnectorDefinition = {
  id: 'moysklad',
  name: MOYSKLAD_NAME,
  Card: MoySkladConnectorCard,
};

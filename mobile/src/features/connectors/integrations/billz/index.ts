import type { ConnectorDefinition } from '../../types';
import { BILLZ_NAME, BillzConnectorCard } from './components/BillzConnectorCard';

export { BillzPage } from './BillzPage';
export { BillzClientPage } from './ClientPage';
export type { BillzClient, BillzProduct, BillzSale } from './billz.api';

/** BILLZ's entry in the connectors registry. */
export const billzConnector: ConnectorDefinition = {
  id: 'billz',
  name: BILLZ_NAME,
  Card: BillzConnectorCard,
};

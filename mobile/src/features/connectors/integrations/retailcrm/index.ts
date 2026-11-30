import type { ConnectorDefinition } from '../../types';
import { RETAILCRM_NAME, RetailcrmConnectorCard } from './components/RetailcrmConnectorCard';

export { RetailcrmCustomerPage } from './CustomerPage';
export { RetailcrmOrderPage } from './OrderPage';
export { RetailcrmPage } from './RetailcrmPage';
export type { RetailcrmCustomer, RetailcrmOrder } from './retailcrm.api';

/** RetailCRM's entry in the connectors registry. */
export const retailcrmConnector: ConnectorDefinition = {
  id: 'retailcrm',
  name: RETAILCRM_NAME,
  Card: RetailcrmConnectorCard,
};

import type { ConnectorDefinition } from '../../types';
import { ESKIZ_NAME, EskizConnectorCard } from './components/EskizConnectorCard';

export { EskizSmsPage } from './SmsHistoryPage';
export type { EskizAccount, EskizSms } from './eskiz.api';

/** Eskiz SMS's entry in the connectors registry. */
export const eskizConnector: ConnectorDefinition = {
  id: 'eskiz',
  name: ESKIZ_NAME,
  Card: EskizConnectorCard,
};

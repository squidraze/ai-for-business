import { billzConnector } from './integrations/billz';
import { bitrix24Connector } from './integrations/bitrix24';
import { eskizConnector } from './integrations/eskiz';
import { gmailConnector } from './integrations/gmail';
import { googleSheetsConnector } from './integrations/google_sheets';
import { moyskladConnector } from './integrations/moysklad';
import { retailcrmConnector } from './integrations/retailcrm';
import { telegramConnector } from './integrations/telegram';
import { telegramBotConnector } from './integrations/telegram_bot';
import type { ConnectorDefinition } from './types';

/**
 * Every integration on the Connectors tab, in display order. Adding an
 * integration = a folder in `integrations/` and one line here.
 */
export const CONNECTORS: ConnectorDefinition[] = [
  telegramBotConnector,
  telegramConnector,
  gmailConnector,
  googleSheetsConnector,
  bitrix24Connector,
  retailcrmConnector,
  billzConnector,
  moyskladConnector,
  eskizConnector,
];

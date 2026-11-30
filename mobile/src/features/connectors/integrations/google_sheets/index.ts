import type { ConnectorDefinition } from '../../types';
import { GOOGLE_SHEETS_NAME, GoogleSheetsConnectorCard } from './components/GoogleSheetsConnectorCard';

export { GoogleSheetsSpreadsheetPage } from './SpreadsheetPage';
export { GoogleSheetsSpreadsheetsPage } from './SpreadsheetsPage';
export type { SheetTab, Spreadsheet, SpreadsheetDetail } from './google_sheets.api';

/** Google Sheets' entry in the connectors registry. */
export const googleSheetsConnector: ConnectorDefinition = {
  id: 'google_sheets',
  name: GOOGLE_SHEETS_NAME,
  Card: GoogleSheetsConnectorCard,
};

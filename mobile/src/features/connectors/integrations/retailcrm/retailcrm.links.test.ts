import * as WebBrowser from 'expo-web-browser';
import { Alert, Linking } from 'react-native';

import { openInRetailcrm } from './retailcrm.links';

const openBrowserAsync = WebBrowser.openBrowserAsync as jest.Mock;

describe('openInRetailcrm', () => {
  let openURL: jest.SpyInstance;
  let alert: jest.SpyInstance;

  beforeEach(() => {
    openURL = jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined);
    alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  });
  afterEach(() => {
    openURL.mockRestore();
    alert.mockRestore();
    openBrowserAsync.mockReset().mockResolvedValue({ type: 'dismiss' });
  });

  it('opens the page in the in-app browser', async () => {
    await openInRetailcrm('https://shop.retailcrm.ru/orders/1', 'failed');
    expect(openBrowserAsync).toHaveBeenCalledWith('https://shop.retailcrm.ru/orders/1');
    expect(openURL).not.toHaveBeenCalled();
  });

  it('falls back to the system browser', async () => {
    openBrowserAsync.mockRejectedValueOnce(new Error('no browser'));
    await openInRetailcrm('https://x/1', 'failed');
    expect(openURL).toHaveBeenCalledWith('https://x/1');
    expect(alert).not.toHaveBeenCalled();
  });

  it('shows an alert with the fallback text when nothing can open it', async () => {
    openBrowserAsync.mockRejectedValueOnce(new Error('no browser'));
    openURL.mockRejectedValueOnce({});
    await openInRetailcrm('https://x/1', 'Could not open');
    await new Promise((resolve) => setImmediate(resolve));
    expect(alert).toHaveBeenCalledWith('RetailCRM', 'Could not open');
  });
});

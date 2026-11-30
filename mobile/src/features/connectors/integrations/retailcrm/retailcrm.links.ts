import * as WebBrowser from 'expo-web-browser';
import { Alert, Linking } from 'react-native';

import { errorMessage } from '@/lib/api';

import { RETAILCRM_NAME } from './components/RetailcrmConnectorCard';

/** Opens a RetailCRM web page in the in-app browser, falling back to the system one. */
export async function openInRetailcrm(url: string, failedText: string) {
  try {
    await WebBrowser.openBrowserAsync(url);
  } catch {
    Linking.openURL(url).catch((e) => Alert.alert(RETAILCRM_NAME, errorMessage(e, failedText)));
  }
}

import type { ConnectorDefinition } from '../../types';
import { TELEGRAM_BOT_NAME, TelegramBotConnectorCard } from './components/TelegramBotConnectorCard';

export { TelegramBotChatPage } from './ChatPage';
export { TelegramBotChatsPage } from './ChatsPage';
export { TelegramBotConnectPage } from './ConnectPage';
export type {
  TelegramBotAccount,
  TelegramBotChat,
  TelegramBotMessage,
  TelegramBotState,
  TelegramBotStatus,
} from './telegram_bot.api';

/** Telegram through our Business bot: the recommended way, listed before the full-account login. */
export const telegramBotConnector: ConnectorDefinition = {
  id: 'telegram_bot',
  name: TELEGRAM_BOT_NAME,
  Card: TelegramBotConnectorCard,
};

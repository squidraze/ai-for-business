import { router } from 'expo-router';
import { Bot, MessagesSquare, ShieldCheck } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { PrimaryButton } from '@/components/PrimaryButton';
import { joinParts } from '@/lib/format';
import { useColors } from '@/lib/theme';

import { ConnectedActions, ConnectorCard } from '../../../../components';
import { useDisconnect } from '../../../../connectors.hooks';
import type { ConnectorCardProps } from '../../../../types';
import { telegramBotApi, type TelegramBotAccount } from '../../telegram_bot.api';

export const TELEGRAM_BOT_NAME = 'Telegram';
const TINT = '#29a9eb';

/** Telegram through our Business bot on the Connectors tab — the recommended way. */
export function TelegramBotConnectorCard({ status }: ConnectorCardProps) {
  const { t } = useTranslation();
  const c = useColors();
  const disconnect = useDisconnect({ name: TELEGRAM_BOT_NAME, disconnect: telegramBotApi.disconnect });
  const connected = !!status?.connected;
  const account = (status?.account ?? null) as TelegramBotAccount | null;
  const username = typeof account?.username === 'string' && account.username ? `@${account.username}` : null;

  return (
    <ConnectorCard
      name={TELEGRAM_BOT_NAME}
      icon={Bot}
      tint={TINT}
      connected={connected}
      description={t('telegramBot.card.description')}
      account={
        connected
          ? {
              title: joinParts([account?.first_name, account?.last_name]) || t('telegramBot.card.account'),
              lines: [username, t('telegramBot.card.viaBot')],
            }
          : undefined
      }
    >
      {connected ? (
        <ConnectedActions
          openLabel={t('telegramBot.card.open')}
          openIcon={MessagesSquare}
          onOpen={() => router.push('/telegram-bot')}
          onDisconnect={disconnect.confirm}
          disconnecting={disconnect.isPending}
        />
      ) : (
        <>
          <View className="-mt-1.5 mb-3.5 flex-row items-center">
            <ShieldCheck size={15} color={c.success} />
            <Text className="ml-1.5 flex-1 text-sm font-medium text-green-600 dark:text-green-400">
              {t('telegramBot.card.recommended')}
            </Text>
          </View>
          <PrimaryButton
            size="md"
            label={t('telegramBot.card.connect')}
            onPress={() => router.push('/telegram-bot/connect')}
          />
        </>
      )}
    </ConnectorCard>
  );
}

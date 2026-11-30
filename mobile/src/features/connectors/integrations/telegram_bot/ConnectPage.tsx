import { router } from 'expo-router';
import { MessagesSquare, RotateCw, Send, ServerOff } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityIndicator, Linking, RefreshControl, ScrollView, Text, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { FormError } from '@/components/FormError';
import { PageHeader } from '@/components/PageHeader';
import { PrimaryButton } from '@/components/PrimaryButton';
import { Skeleton } from '@/components/Skeleton';
import { ErrorView } from '@/components/StateView';
import { errorMessage } from '@/lib/api';
import { joinParts } from '@/lib/format';
import { CARD_SURFACE, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { BotFacts } from './components/BotFacts';
import { SetupSteps } from './components/SetupSteps';
import { StatusNotice } from './components/StatusNotice';
import { botChatUrl, type TelegramBotStatus } from './telegram_bot.api';
import { isNotConfiguredError } from './telegram_bot.errors';
import { useStatusPollWindow, useTelegramBotLink, useTelegramBotStatus } from './telegram_bot.hooks';
import { shouldOfferCheckAgain, statusPollInterval } from './telegram_bot.polling';

/** The route of the old MTProto integration (navigation only, no code import). */
const FULL_ACCOUNT_CONNECT_ROUTE = '/telegram/connect';
const NEUTRAL_BUTTON = {
  colorClassName: 'bg-zinc-200 dark:bg-zinc-800',
  textClassName: 'text-zinc-800 dark:text-zinc-50',
} as const;

function ConnectSkeleton() {
  return (
    <View className="gap-4 p-4" accessibilityRole="progressbar" accessibilityState={{ busy: true }}>
      <Skeleton height={64} radius={16} />
      <View className={`${CARD_SURFACE} gap-3 p-4`}>
        <Skeleton width="50%" height={16} />
        <Skeleton width="90%" />
        <Skeleton width="80%" />
        <Skeleton width="85%" />
      </View>
      <Skeleton height={48} radius={16} />
      <View className={`${CARD_SURFACE} gap-3 p-4`}>
        <Skeleton width="85%" />
        <Skeleton width="75%" />
        <Skeleton width="80%" />
      </View>
    </View>
  );
}

/**
 * Connect Telegram through our Business bot: open the bot (one-time deep link),
 * press Start, then add it in Telegram Business → Chatbots. Shows the live
 * status; polls only for a bounded time after "Open Telegram".
 */
export function TelegramBotConnectPage() {
  const c = useColors();
  const { t } = useTranslation();
  const pollWindow = useStatusPollWindow();
  const status = useTelegramBotStatus(pollWindow.startedAt);
  const link = useTelegramBotLink();
  const [linkError, setLinkError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const data: TelegramBotStatus | undefined = status.data;
  const state = data?.state;
  const now = Date.now();
  const polling = statusPollInterval(state, pollWindow.startedAt, now) !== false;
  const checkAgain = shouldOfferCheckAgain(state, pollWindow.startedAt, now);

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await status.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  const openTelegram = async () => {
    setLinkError(null);
    try {
      // Once linked, the bot chat is enough; otherwise get a fresh start link.
      let url = state === 'linked' ? botChatUrl(data?.bot_username) : null;
      if (!url) url = (await link.mutateAsync())?.url ?? null;
      if (typeof url !== 'string' || !url) throw new Error(t('telegramBot.connect.noLink'));
      pollWindow.start();
      await Linking.openURL(url);
    } catch (e) {
      setLinkError(errorMessage(e));
      if (isNotConfiguredError(e)) void status.refetch();
    }
  };

  const checkNow = () => {
    pollWindow.start();
    void status.refetch();
  };

  const accountName = joinParts([data?.account?.first_name, data?.account?.last_name]);
  const botHandle = data?.bot_username ? `@${data.bot_username.replace(/^@/, '')}` : '';

  const notice = () => {
    switch (state) {
      case 'connected':
        return (
          <StatusNotice
            tone="success"
            title={t('telegramBot.connect.connectedTitle')}
            text={accountName ? t('telegramBot.connect.connectedAs', { name: accountName }) : undefined}
          />
        );
      case 'linked':
        return (
          <StatusNotice
            tone="info"
            title={t('telegramBot.connect.linkedTitle')}
            text={t('telegramBot.connect.linkedText', { bot: botHandle || t('telegramBot.connect.ourBot') })}
          />
        );
      case 'disabled':
        return (
          <StatusNotice
            tone="warning"
            title={t('telegramBot.connect.disabledTitle')}
            text={t('telegramBot.connect.disabledText')}
          />
        );
      default:
        return (
          <StatusNotice
            tone="info"
            title={t('telegramBot.connect.introTitle')}
            text={t('telegramBot.connect.introText')}
          />
        );
    }
  };

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={t('telegramBot.connect.title')} />
      <FeatureBoundary name="telegram_bot/connect" onReset={() => void status.refetch()} fullScreen>
        <AsyncState
          query={status}
          skeleton={<ConnectSkeleton />}
          // "The server has no bot" is a successful status, shown as an error with Retry.
          isEmpty={state === 'not_configured'}
          empty={
            <ErrorView
              icon={ServerOff}
              title={t('telegramBot.connect.notConfiguredTitle')}
              message={t('telegramBot.connect.notConfiguredText')}
              onRetry={() => void status.refetch()}
            />
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          <ScrollView
            contentContainerStyle={{ padding: 16, gap: 16 }}
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={() => void onRefresh()}
                tintColor={c.primary}
                colors={[c.primary]}
              />
            }
          >
            {notice()}
            <FormError message={linkError} />

            {state === 'connected' ? (
              <>
                {data?.can_reply === false ? (
                  <StatusNotice
                    tone="warning"
                    title={t('telegramBot.connect.noReplyTitle')}
                    text={t('telegramBot.connect.noReplyText')}
                  />
                ) : null}
                <PrimaryButton
                  size="base"
                  label={t('telegramBot.card.open')}
                  icon={MessagesSquare}
                  onPress={() => router.replace('/telegram-bot')}
                />
              </>
            ) : (
              <>
                <SetupSteps botUsername={data?.bot_username ?? null} done={state === 'linked' ? 1 : 0} />
                <View className="gap-2.5">
                  <PrimaryButton
                    size="base"
                    label={t('telegramBot.connect.openTelegram')}
                    icon={Send}
                    onPress={() => void openTelegram()}
                    loading={link.isPending}
                  />
                  {polling ? (
                    <View className="flex-row items-center justify-center py-1">
                      <ActivityIndicator size="small" color={c.muted} />
                      <Text className={`ml-2 text-sm ${TERTIARY_LABEL_TEXT}`}>
                        {t('telegramBot.connect.waiting')}
                      </Text>
                    </View>
                  ) : null}
                  {checkAgain ? (
                    <PrimaryButton
                      size="base"
                      label={t('telegramBot.connect.checkAgain')}
                      icon={RotateCw}
                      onPress={checkNow}
                      loading={status.isFetching && !refreshing}
                      iconColor={c.text}
                      {...NEUTRAL_BUTTON}
                    />
                  ) : null}
                </View>
              </>
            )}

            <BotFacts />

            {state !== 'connected' ? (
              <PrimaryButton
                size="md"
                label={t('telegramBot.connect.fullAccount')}
                onPress={() => router.push(FULL_ACCOUNT_CONNECT_ROUTE)}
                colorClassName="bg-transparent"
                textClassName="text-primary"
                iconColor={c.primary}
              />
            ) : null}
          </ScrollView>
        </AsyncState>
      </FeatureBoundary>
    </View>
  );
}

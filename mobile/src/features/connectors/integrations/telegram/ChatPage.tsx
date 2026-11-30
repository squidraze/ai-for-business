import { MessageCircle } from 'lucide-react-native';
import { useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityIndicator, Alert, FlatList, KeyboardAvoidingView, Platform, Text } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { SkeletonList } from '@/components/Skeleton';
import { EmptyView } from '@/components/StateView';
import { errorMessage, parseApiError } from '@/lib/api';
import { useColors } from '@/lib/theme';

import { ComposerBar, NotConnected } from '../../components';
import { isNotConnectedError } from '../../errors';
import { MessageBubble } from './components/MessageBubble';
import { TELEGRAM_NAME } from './components/TelegramConnectorCard';
import { useTelegramChat } from './telegram.hooks';
import { MESSAGE_MAX, validateMessageText } from './telegram.validation';

/** One Telegram chat: messages (newest at the bottom, older on scroll) and a composer. */
export function TelegramChatPage() {
  const c = useColors();
  const { t, i18n } = useTranslation();
  const params = useLocalSearchParams<{ chatId: string; title?: string; type?: string }>();
  const chatId = params.chatId ?? '';
  const isGroup = params.type === 'group' || params.type === 'channel';
  const [draft, setDraft] = useState('');
  // a 422 `fields.text` code from the server, shown until the text changes
  const [serverTextError, setServerTextError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const { latest, messages, loadOlder, loadingOlder, send, sending } = useTelegramChat(chatId);

  const text = draft.trim();
  // empty is "nothing to send" (the button is disabled), not an error to show
  const clientTextError = text ? validateMessageText(text) : null;
  const textErrorCode = serverTextError ?? clientTextError;
  const describeTextError = (code: string) => {
    if (code === 'too_long') return t('telegram.messageTooLong', { length: text.length, max: MESSAGE_MAX });
    const key = `validation.${code}`;
    return i18n.exists(key) ? t(key) : t('validation.invalid');
  };

  const onChangeDraft = (value: string) => {
    setDraft(value);
    setServerTextError(null);
  };

  const onSend = async () => {
    if (!text || sending || clientTextError) return;
    try {
      await send(text);
      setDraft('');
    } catch (e) {
      const fieldCode = parseApiError(e).fields.text;
      if (fieldCode) {
        setServerTextError(fieldCode);
        return;
      }
      Alert.alert(t('telegram.notSent'), errorMessage(e));
    }
  };

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await latest.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <KeyboardAvoidingView
      style={{ flex: 1, backgroundColor: c.bg }}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
    >
      <PageHeader title={params.title || t('telegram.chatFallback')} inlineTitle />
      <FeatureBoundary name="telegram/messages" onReset={() => void latest.refetch()} resetKey={chatId} fullScreen>
        {/* An inverted list flips its ListEmptyComponent, so the empty state stays
            in AsyncState (with its own pull-to-refresh). */}
        <AsyncState
          query={latest}
          isEmpty={messages.length === 0}
          skeleton={<SkeletonList avatar={false} />}
          empty={<EmptyView icon={MessageCircle} title={t('telegram.noMessages')} />}
          error={(error) =>
            isNotConnectedError(error) ? <NotConnected name={TELEGRAM_NAME} message={errorMessage(error)} /> : null
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          <FlatList
            inverted
            data={messages}
            keyExtractor={(item) => String(item.id)}
            contentContainerStyle={{ paddingHorizontal: 10, paddingVertical: 8, flexGrow: 1 }}
            onEndReached={() => void loadOlder()}
            onEndReachedThreshold={0.3}
            ListFooterComponent={
              loadingOlder ? <ActivityIndicator style={{ margin: 12 }} color={c.primary} /> : undefined
            }
            renderItem={({ item, index }) => {
              const above = messages[index + 1];
              const showSender =
                isGroup && !item.out && !!item.sender_name && above?.sender_id !== item.sender_id;
              return <MessageBubble message={item} showSender={showSender} />;
            }}
          />
        </AsyncState>
      </FeatureBoundary>
      {textErrorCode ? (
        <Text
          accessibilityRole="alert"
          style={{ color: c.danger, backgroundColor: c.card, fontSize: 13, paddingHorizontal: 16, paddingTop: 6 }}
        >
          {describeTextError(textErrorCode)}
        </Text>
      ) : null}
      <ComposerBar
        value={draft}
        onChangeText={onChangeDraft}
        onSend={() => void onSend()}
        sending={sending}
        placeholder={t('telegram.messagePlaceholder')}
      />
    </KeyboardAvoidingView>
  );
}

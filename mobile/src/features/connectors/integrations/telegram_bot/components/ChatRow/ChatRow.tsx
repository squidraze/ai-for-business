import { Clock } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { Text, TouchableOpacity, View } from 'react-native';

import { Avatar } from '@/components/Avatar';
import { relativeTime } from '@/lib/format';
import { LABEL_TEXT, TERTIARY_LABEL_TEXT, useLabelColors } from '@/lib/screen';

import type { TelegramBotChat } from '../../telegram_bot.api';

/**
 * One private chat seen by the bot: avatar, title, time, last message, unread
 * badge, and a muted "Reply window closed" marker where the bot can't answer.
 */
export function ChatRow({ chat, onPress }: { chat: TelegramBotChat; onPress: () => void }) {
  const { t } = useTranslation();
  const labels = useLabelColors();
  const last = chat.last_message;
  const unread = typeof chat.unread_count === 'number' ? chat.unread_count : 0;
  const title = (typeof chat.title === 'string' && chat.title) || t('telegramBot.unnamed');
  const preview = last ? `${last.out ? t('telegramBot.you') : ''}${last.text || t('telegramBot.mediaPreview')}` : ' ';
  const canReply = chat.can_reply !== false;

  return (
    <TouchableOpacity activeOpacity={0.6} className="flex-row items-center px-3 py-2.5" onPress={onPress}>
      <Avatar name={title} seed={String(chat.id ?? '')} size={52} />
      <View className="ml-3 flex-1">
        <View className="flex-row items-center justify-between">
          <Text className={`mr-2 flex-1 text-base font-semibold ${LABEL_TEXT}`} numberOfLines={1}>
            {title}
          </Text>
          <Text className={`text-xs ${TERTIARY_LABEL_TEXT}`}>{relativeTime(last?.date)}</Text>
        </View>
        <View className="flex-row items-center justify-between">
          <Text className={`mr-2 mt-0.5 flex-1 text-sm ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
            {preview}
          </Text>
          {unread > 0 ? (
            <View className="mt-0.5 h-[22px] min-w-[22px] items-center justify-center rounded-full bg-primary px-1.5">
              <Text className="text-xs font-bold text-white">{unread > 999 ? '999+' : unread}</Text>
            </View>
          ) : null}
        </View>
        {!canReply ? (
          <View className="mt-1 flex-row items-center">
            <Clock size={12} color={labels.tertiary} />
            <Text className={`ml-1 text-xs ${TERTIARY_LABEL_TEXT}`}>{t('telegramBot.replyClosed')}</Text>
          </View>
        ) : null}
      </View>
    </TouchableOpacity>
  );
}

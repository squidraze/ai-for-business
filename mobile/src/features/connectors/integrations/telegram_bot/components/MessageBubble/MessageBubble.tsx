import { FileText, Image, MapPin, Mic, Paperclip, Smile, User, Video, type LucideIcon } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { StyleSheet, Text, View } from 'react-native';

import { timeOfDay } from '@/lib/format';
import { useColors } from '@/lib/theme';

import type { TelegramBotMessage } from '../../telegram_bot.api';

/** Media kinds with their own label; anything else is "Attachment". */
const MEDIA_ICONS: Record<string, LucideIcon> = {
  photo: Image,
  video: Video,
  video_note: Video,
  animation: Video,
  document: FileText,
  audio: Mic,
  voice: Mic,
  sticker: Smile,
  contact: User,
  location: MapPin,
};

/** One message bubble: media placeholder, text, time and the "edited" marker. */
export function MessageBubble({ message }: { message: TelegramBotMessage }) {
  const c = useColors();
  const { t } = useTranslation();
  const out = !!message.out;
  const fg = out ? c.bubbleOutText : c.text;
  const meta = out ? 'rgba(255,255,255,0.75)' : c.muted;
  const media = typeof message.media === 'string' && message.media ? message.media : null;
  const known = media !== null && media in MEDIA_ICONS;
  const MediaIcon = media ? (known ? MEDIA_ICONS[media] : Paperclip) : undefined;
  const text = typeof message.text === 'string' ? message.text : '';

  return (
    <View style={[styles.row, { justifyContent: out ? 'flex-end' : 'flex-start' }]}>
      <View
        style={[
          styles.bubble,
          out
            ? { backgroundColor: c.bubbleOut, borderBottomRightRadius: 4 }
            : {
                backgroundColor: c.bubbleIn,
                borderBottomLeftRadius: 4,
                borderColor: c.border,
                borderWidth: StyleSheet.hairlineWidth,
              },
        ]}
      >
        {MediaIcon ? (
          <View style={styles.media}>
            <MediaIcon size={16} color={fg} />
            <Text style={[styles.mediaText, { color: fg }]}>
              {t(known ? `telegramBot.media.${media}` : 'telegramBot.media.other')}
            </Text>
          </View>
        ) : null}
        {text ? <Text style={[styles.text, { color: fg }]}>{text}</Text> : null}
        <Text style={[styles.time, { color: meta }]}>
          {message.edited ? `${t('telegramBot.edited')} · ` : ''}
          {timeOfDay(message.date)}
        </Text>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', marginVertical: 2 },
  bubble: { maxWidth: '80%', borderRadius: 18, paddingHorizontal: 12, paddingVertical: 7 },
  text: { fontSize: 16, lineHeight: 21 },
  time: { fontSize: 11, alignSelf: 'flex-end', marginTop: 2 },
  media: { flexDirection: 'row', alignItems: 'center', marginBottom: 2 },
  mediaText: { fontSize: 14, fontStyle: 'italic', marginLeft: 5 },
});

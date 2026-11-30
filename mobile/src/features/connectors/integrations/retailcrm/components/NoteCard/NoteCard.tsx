import { Text, View } from 'react-native';

import { fullDate } from '@/lib/format';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { RetailcrmNote } from '../../retailcrm.api';

/** A note on a customer. */
export function NoteCard({ note }: { note: RetailcrmNote }) {
  const date = fullDate(note.created_at);
  return (
    <View className={`${CARD_SURFACE} p-3`}>
      {date ? <Text className={`mb-1.5 text-xs ${TERTIARY_LABEL_TEXT}`}>{date}</Text> : null}
      <Text className={`text-[15px] leading-[21px] ${LABEL_TEXT}`} selectable>
        {typeof note.text === 'string' ? note.text.trim() : ''}
      </Text>
    </View>
  );
}

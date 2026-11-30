import { Clock } from 'lucide-react-native';
import { StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useColors } from '@/lib/theme';

/**
 * In place of the composer when Telegram doesn't let the bot reply in this
 * chat: says why, sits where the composer would.
 */
export function ReplyClosedBar({ title, message }: { title: string; message: string }) {
  const c = useColors();
  const insets = useSafeAreaInsets();
  return (
    <View
      style={[
        styles.bar,
        { backgroundColor: c.card, borderTopColor: c.border, paddingBottom: Math.max(insets.bottom, 10) },
      ]}
      accessibilityRole="text"
    >
      <Clock size={18} color={c.muted} style={styles.icon} />
      <View style={styles.body}>
        <Text style={[styles.title, { color: c.text }]}>{title}</Text>
        <Text style={[styles.text, { color: c.muted }]}>{message}</Text>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    paddingHorizontal: 14,
    paddingTop: 10,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  icon: { marginTop: 2, marginRight: 10 },
  body: { flex: 1 },
  title: { fontSize: 14, fontWeight: '600' },
  text: { fontSize: 13, lineHeight: 18, marginTop: 2 },
});

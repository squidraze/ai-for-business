import { CircleAlert, CircleCheck, Info, type LucideIcon } from 'lucide-react-native';
import type { ReactNode } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { useColors } from '@/lib/theme';

export type NoticeTone = 'success' | 'info' | 'warning';

/** A tinted panel with an icon, a title and a line of text — the connect status. */
export function StatusNotice({
  tone,
  title,
  text,
  children,
}: {
  tone: NoticeTone;
  title: string;
  text?: string;
  children?: ReactNode;
}) {
  const c = useColors();
  const palette: Record<NoticeTone, { bg: string; fg: string; icon: LucideIcon }> = {
    success: { bg: c.successBg, fg: c.success, icon: CircleCheck },
    info: { bg: c.primaryBg, fg: c.primary, icon: Info },
    warning: { bg: c.warningBg, fg: c.warning, icon: CircleAlert },
  };
  const { bg, fg, icon: Icon } = palette[tone];

  return (
    <View style={[styles.box, { backgroundColor: bg }]}>
      <Icon size={20} color={fg} style={styles.icon} />
      <View style={styles.body}>
        <Text style={[styles.title, { color: c.text }]}>{title}</Text>
        {text ? <Text style={[styles.text, { color: c.text }]}>{text}</Text> : null}
        {children}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  box: { flexDirection: 'row', alignItems: 'flex-start', borderRadius: 16, padding: 14 },
  icon: { marginTop: 1, marginRight: 10 },
  body: { flex: 1 },
  title: { fontSize: 15, fontWeight: '600', lineHeight: 21 },
  text: { fontSize: 14, lineHeight: 20, marginTop: 3, opacity: 0.85 },
});

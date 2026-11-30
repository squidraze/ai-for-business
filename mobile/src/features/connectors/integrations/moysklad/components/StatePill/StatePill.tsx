import { Text, View } from 'react-native';

import { SECONDARY_LABEL_TEXT } from '@/lib/screen';

/** An order status: the colour МойСклад gives it as a dot, and its name. */
export function StatePill({ label, color }: { label?: string | null; color?: string | null }) {
  if (!label) return null;
  return (
    <View className="max-w-[200px] flex-row items-center self-start rounded-full bg-zinc-100 px-2 py-0.5 dark:bg-zinc-800">
      {/* The dot is the status colour set in МойСклад (data, the same in both themes); brand colour if none. */}
      <View
        className="mr-1.5 h-2 w-2 rounded-full bg-primary"
        style={typeof color === 'string' && color ? { backgroundColor: color } : undefined}
      />
      <Text className={`shrink text-xs font-semibold ${SECONDARY_LABEL_TEXT}`} numberOfLines={1}>
        {label}
      </Text>
    </View>
  );
}

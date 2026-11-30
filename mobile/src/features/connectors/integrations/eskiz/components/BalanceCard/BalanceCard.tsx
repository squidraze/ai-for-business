import { RotateCw, Wallet } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { Text, TouchableOpacity, View } from 'react-native';

import { Skeleton } from '@/components/Skeleton';
import { formatMoney } from '@/lib/format';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT, useCardShadow } from '@/lib/screen';
import { useColors } from '@/lib/theme';

/** The account's SMS balance on top of the history list: loading, error with retry, or the amount. */
export function BalanceCard({
  balance,
  currency,
  loading,
  error,
  onRetry,
}: {
  balance: number | null | undefined;
  currency: string | undefined;
  loading: boolean;
  /** Translated error text when the balance couldn't be read (and there is no older value). */
  error: string | null;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  const c = useColors();
  const shadow = useCardShadow();
  const amount = formatMoney(balance, currency || 'UZS');

  return (
    <View className={`${CARD_SURFACE} mx-3.5 mb-3 mt-1 flex-row items-center p-4`} style={shadow}>
      <View className="mr-3 h-11 w-11 items-center justify-center rounded-xl bg-primary/15">
        <Wallet size={22} color={c.primary} />
      </View>
      <View className="flex-1">
        <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('eskiz.balance')}</Text>
        {loading ? (
          <Skeleton width="55%" height={22} radius={6} style={{ marginTop: 6 }} />
        ) : error ? (
          <Text className="mt-1 text-sm text-red-600 dark:text-red-400" numberOfLines={2}>
            {error}
          </Text>
        ) : (
          <Text className={`mt-0.5 text-2xl font-bold ${LABEL_TEXT}`} numberOfLines={1}>
            {amount || '—'}
          </Text>
        )}
      </View>
      {error && !loading ? (
        <TouchableOpacity
          onPress={onRetry}
          hitSlop={10}
          accessibilityRole="button"
          accessibilityLabel={t('common.retry')}
          className="ml-2"
        >
          <RotateCw size={22} color={c.primary} />
        </TouchableOpacity>
      ) : null}
    </View>
  );
}

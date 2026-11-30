import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { formatMoney, fullDate, joinParts } from '@/lib/format';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

import type { BillzDebt } from '../../billz.api';

const STATUS_STYLE: Record<string, { pill: string; text: string }> = {
  overdue: { pill: 'bg-red-500/15', text: 'text-red-600 dark:text-red-400' },
  unpaid: { pill: 'bg-amber-500/15', text: 'text-amber-700 dark:text-amber-400' },
  partial_paid: { pill: 'bg-amber-500/15', text: 'text-amber-700 dark:text-amber-400' },
  fully_paid: { pill: 'bg-green-500/15', text: 'text-green-700 dark:text-green-400' },
};
const NEUTRAL = { pill: 'bg-zinc-100 dark:bg-zinc-800', text: TERTIARY_LABEL_TEXT };

/** One customer debt: what's left, status, due date, shop. */
export function DebtCard({ debt }: { debt: BillzDebt }) {
  const { t } = useTranslation();
  const status = typeof debt.status === 'string' ? debt.status : '';
  const style = STATUS_STYLE[status] ?? NEUTRAL;
  const left = formatMoney(debt.left ?? debt.amount);
  const meta = joinParts(
    [
      debt.order_number ? `#${debt.order_number}` : null,
      debt.shop_name,
      debt.repayment_date ? t('billz.dueDate', { date: fullDate(debt.repayment_date) }) : null,
    ],
    ' · ',
  );

  return (
    <View className={`${CARD_SURFACE} px-4 py-3`}>
      <View className="flex-row items-center justify-between">
        <Text className={`text-[17px] font-bold ${LABEL_TEXT}`}>{left || '—'}</Text>
        {status ? (
          <View className={`rounded-full px-2 py-0.5 ${style.pill}`}>
            <Text className={`text-xs font-semibold ${style.text}`}>
              {t(`billz.debtStatus.${status}`, { defaultValue: status })}
            </Text>
          </View>
        ) : null}
      </View>
      {typeof debt.amount === 'number' ? (
        <Text className={`mt-0.5 text-[13px] ${TERTIARY_LABEL_TEXT}`}>
          {t('billz.debtOf', { paid: formatMoney(debt.paid_amount ?? 0), amount: formatMoney(debt.amount) })}
        </Text>
      ) : null}
      {meta ? (
        <Text className={`mt-1 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={2}>
          {meta}
        </Text>
      ) : null}
      {debt.comment ? (
        <Text className={`mt-1 text-[13px] ${LABEL_TEXT}`} numberOfLines={3}>
          {debt.comment}
        </Text>
      ) : null}
    </View>
  );
}

import { router, useLocalSearchParams } from 'expo-router';
import { ExternalLink, User } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RefreshControl, ScrollView, Text, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { PrimaryButton } from '@/components/PrimaryButton';
import { SkeletonList } from '@/components/Skeleton';
import { errorMessage } from '@/lib/api';
import { formatMoney, fullDate } from '@/lib/format';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { NotConnected, RowDivider } from '../../components';
import { isNotConnectedError } from '../../errors';
import type { RetailcrmOrderDetail } from './retailcrm.api';
import { useRetailcrmOrder } from './retailcrm.hooks';
import { openInRetailcrm } from './retailcrm.links';
import { FieldRows, mailHref, telHref } from './components/FieldRows';
import { RETAILCRM_NAME } from './components/RetailcrmConnectorCard';
import { StatusPill } from './components/StatusPill';

/** One order: status, total, customer, items, delivery and comments. */
export function RetailcrmOrderPage() {
  const c = useColors();
  const { t } = useTranslation();
  const params = useLocalSearchParams<{ id: string }>();
  const id = typeof params.id === 'string' ? params.id : '';
  const query = useRetailcrmOrder(id);
  const [refreshing, setRefreshing] = useState(false);
  const number = query.data?.number;

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await query.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  const renderOrder = (order: RetailcrmOrderDetail) => {
    const total = formatMoney(order.total, order.currency);
    const items = Array.isArray(order.items) ? order.items : [];
    const comments = [
      { key: 'customer', label: t('retailcrm.fields.customerComment'), text: order.customer_comment },
      { key: 'manager', label: t('retailcrm.fields.managerComment'), text: order.manager_comment },
      { key: 'status', label: t('retailcrm.fields.statusComment'), text: order.status_comment },
    ].filter((row) => typeof row.text === 'string' && row.text.trim() !== '');

    return (
      <ScrollView
        contentContainerStyle={{ padding: 16, gap: 12, paddingBottom: 32 }}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={() => void onRefresh()}
            tintColor={c.primary}
            colors={[c.primary]}
          />
        }
      >
        <View className="flex-row items-center justify-between">
          <View className="mr-2 shrink">
            <StatusPill label={order.status_name || order.status} />
          </View>
          {total ? <Text className={`text-[22px] font-bold ${LABEL_TEXT}`}>{total}</Text> : null}
        </View>

        <FieldRows
          rows={[
            { key: 'customer', label: t('retailcrm.fields.customer'), value: order.customer_name },
            {
              key: 'phone',
              label: t('retailcrm.fields.phone'),
              value: order.phone,
              href: telHref(order.phone),
            },
            { key: 'email', label: t('retailcrm.fields.email'), value: order.email, href: mailHref(order.email) },
            { key: 'created', label: t('retailcrm.fields.created'), value: fullDate(order.created_at) },
            { key: 'paid', label: t('retailcrm.fields.paidAt'), value: fullDate(order.paid_at) },
            { key: 'address', label: t('retailcrm.fields.delivery'), value: order.delivery_address },
            {
              key: 'deliveryCost',
              label: t('retailcrm.fields.deliveryCost'),
              value: formatMoney(order.delivery_cost, order.currency),
            },
            { key: 'prepaid', label: t('retailcrm.fields.prepaid'), value: formatMoney(order.prepaid, order.currency) },
            { key: 'site', label: t('retailcrm.fields.store'), value: order.site },
          ]}
        />

        <Text className={`mt-2 text-[17px] font-bold ${LABEL_TEXT}`}>
          {items.length ? t('retailcrm.itemsCount', { count: items.length }) : t('retailcrm.items')}
        </Text>
        {items.length === 0 ? (
          <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('retailcrm.noItems')}</Text>
        ) : (
          <View className={`${CARD_SURFACE} px-4 py-1`}>
            {items.map((item, index) => {
              const qty = typeof item.quantity === 'number' ? item.quantity : null;
              const price = formatMoney(item.price, order.currency);
              const lineTotal =
                qty !== null && typeof item.price === 'number' ? formatMoney(item.price * qty, order.currency) : '';
              return (
                <View key={`${index}-${item.name}`}>
                  {index > 0 ? <RowDivider /> : null}
                  <View className="flex-row items-start py-[11px]">
                    <View className="mr-3 flex-1">
                      <Text
                        className={`text-[15px] ${item.canceled ? `line-through ${TERTIARY_LABEL_TEXT}` : LABEL_TEXT}`}
                        selectable
                      >
                        {item.name || t('retailcrm.unnamedItem')}
                      </Text>
                      <Text className={`mt-0.5 text-[13px] ${TERTIARY_LABEL_TEXT}`}>
                        {qty !== null ? t('retailcrm.qtyPrice', { qty, price: price || '—' }) : price}
                      </Text>
                    </View>
                    {lineTotal ? <Text className={`text-[15px] font-semibold ${LABEL_TEXT}`}>{lineTotal}</Text> : null}
                  </View>
                </View>
              );
            })}
          </View>
        )}

        {comments.map((row) => (
          <View key={row.key} className={`${CARD_SURFACE} p-3`}>
            <Text className={`mb-1 text-sm ${TERTIARY_LABEL_TEXT}`}>{row.label}</Text>
            <Text className={`text-[15px] leading-[21px] ${LABEL_TEXT}`} selectable>
              {row.text?.trim()}
            </Text>
          </View>
        ))}

        {order.customer_id ? (
          <PrimaryButton
            size="md"
            label={t('retailcrm.openCustomer')}
            icon={User}
            onPress={() =>
              router.push({ pathname: '/retailcrm/customers/[id]', params: { id: order.customer_id as string } })
            }
          />
        ) : null}
        {order.url ? (
          <PrimaryButton
            size="md"
            label={t('retailcrm.openInCrm')}
            icon={ExternalLink}
            onPress={() => void openInRetailcrm(order.url, t('retailcrm.openFailed'))}
            colorClassName="bg-zinc-200 dark:bg-zinc-800"
            textClassName="text-zinc-800 dark:text-zinc-50"
            iconColor={c.text}
          />
        ) : null}
      </ScrollView>
    );
  };

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={t('retailcrm.order', { number: number || id })} />
      <FeatureBoundary name="retailcrm/order" onReset={() => void query.refetch()} resetKey={id} fullScreen>
        <AsyncState
          query={query}
          skeleton={<SkeletonList count={5} avatar={false} />}
          error={(error) =>
            isNotConnectedError(error) ? <NotConnected name={RETAILCRM_NAME} message={errorMessage(error)} /> : null
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          {() => (query.data ? renderOrder(query.data) : null)}
        </AsyncState>
      </FeatureBoundary>
    </View>
  );
}

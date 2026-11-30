import { useLocalSearchParams } from 'expo-router';
import * as WebBrowser from 'expo-web-browser';
import { ExternalLink } from 'lucide-react-native';
import type { TFunction } from 'i18next';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert, Linking, RefreshControl, ScrollView, Text, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { PrimaryButton } from '@/components/PrimaryButton';
import { SkeletonList } from '@/components/Skeleton';
import { errorMessage } from '@/lib/api';
import { formatMoney, fullDate, joinParts } from '@/lib/format';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { NotConnected, RowDivider } from '../../components';
import { isNotConnectedError } from '../../errors';
import type { MoySkladOrderDetail, MoySkladPosition } from './moysklad.api';
import { useMoySkladOrder } from './moysklad.hooks';
import { MOYSKLAD_NAME } from './components/MoySkladConnectorCard';
import { StatePill } from './components/StatePill';

type FieldRow = { key: string; label: string; value?: string | null; href?: string };

const str = (value: unknown): string | null => (typeof value === 'string' && value.trim() ? value.trim() : null);

function orderRows(o: MoySkladOrderDetail, t: TFunction): FieldRow[] {
  const phone = str(o.agent_phone);
  const email = str(o.agent_email);
  return [
    { key: 'customer', label: t('moysklad.fields.customer'), value: str(o.agent_name) },
    {
      key: 'phone',
      label: t('moysklad.fields.phone'),
      value: phone,
      href: phone ? `tel:${phone.replace(/[^\d+]/g, '')}` : undefined,
    },
    { key: 'email', label: t('moysklad.fields.email'), value: email, href: email ? `mailto:${email}` : undefined },
    { key: 'date', label: t('moysklad.fields.date'), value: fullDate(o.moment) },
    { key: 'paid', label: t('moysklad.fields.paid'), value: formatMoney(o.payed_sum, o.currency) },
    { key: 'shipped', label: t('moysklad.fields.shipped'), value: formatMoney(o.shipped_sum, o.currency) },
    { key: 'address', label: t('moysklad.fields.address'), value: str(o.shipment_address) },
  ];
}

/** One customer order: status, sums, customer, positions and a link to МойСклад. */
export function MoySkladOrderPage() {
  const c = useColors();
  const { t } = useTranslation();
  const params = useLocalSearchParams<{ id: string }>();
  const id = typeof params.id === 'string' ? params.id : '';
  const [refreshing, setRefreshing] = useState(false);
  const query = useMoySkladOrder(id);
  const name = str(query.data?.name);

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await query.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  const openInMoySklad = async (url: string) => {
    try {
      await WebBrowser.openBrowserAsync(url);
    } catch {
      Linking.openURL(url).catch((e) => Alert.alert(MOYSKLAD_NAME, errorMessage(e, t('moysklad.openFailed'))));
    }
  };

  const renderDetail = (order: MoySkladOrderDetail) => {
    const rows = orderRows(order, t).filter((row) => !!row.value);
    const amount = formatMoney(order.sum, order.currency);
    const positions: MoySkladPosition[] = Array.isArray(order.positions) ? order.positions : [];
    const notes = str(order.description);
    const url = str(order.url);

    return (
      <ScrollView
        contentContainerStyle={{ padding: 16, gap: 12 }}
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
            <StatePill label={order.state} color={order.state_color} />
          </View>
          {amount ? <Text className={`text-lg font-bold ${LABEL_TEXT}`}>{amount}</Text> : null}
        </View>

        {rows.length > 0 || notes ? (
          <View className={`${CARD_SURFACE} px-4 py-1`}>
            {rows.map((row, index) => (
              <View key={row.key}>
                {index > 0 ? <RowDivider /> : null}
                <View className="flex-row items-start py-[11px]">
                  <Text className={`w-[110px] text-sm ${TERTIARY_LABEL_TEXT}`}>{row.label}</Text>
                  {row.href ? (
                    <Text
                      className="flex-1 text-right text-[15px] text-primary"
                      onPress={() => void Linking.openURL(row.href!).catch(() => {})}
                    >
                      {row.value}
                    </Text>
                  ) : (
                    <Text className={`flex-1 text-right text-[15px] ${LABEL_TEXT}`} selectable>
                      {row.value}
                    </Text>
                  )}
                </View>
              </View>
            ))}
            {notes ? (
              <View>
                {rows.length > 0 ? <RowDivider /> : null}
                <View className="py-[11px]">
                  <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('moysklad.fields.comment')}</Text>
                  <Text className={`mt-1 text-[15px] leading-[21px] ${LABEL_TEXT}`} selectable>
                    {notes}
                  </Text>
                </View>
              </View>
            ) : null}
          </View>
        ) : null}

        <Text className={`mt-2 text-[17px] font-bold ${LABEL_TEXT}`}>
          {positions.length ? t('moysklad.positionsCount', { count: positions.length }) : t('moysklad.positions')}
        </Text>
        {positions.length === 0 ? (
          <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('moysklad.noPositions')}</Text>
        ) : (
          <View className={`${CARD_SURFACE} px-4 py-1`}>
            {positions.map((position, index) => (
              <View key={position.id || `${index}`}>
                {index > 0 ? <RowDivider /> : null}
                <View className="py-[11px]">
                  <View className="flex-row items-start justify-between">
                    <Text className={`mr-3 flex-1 text-[15px] ${LABEL_TEXT}`} numberOfLines={2}>
                      {str(position.name) ?? t('moysklad.untitledProduct')}
                    </Text>
                    <Text className={`text-[15px] font-semibold ${LABEL_TEXT}`}>
                      {formatMoney(position.sum, order.currency)}
                    </Text>
                  </View>
                  <Text className={`mt-0.5 text-[13px] ${TERTIARY_LABEL_TEXT}`}>
                    {joinParts(
                      [
                        `${formatMoney(position.quantity) || '—'} × ${formatMoney(position.price, order.currency) || '—'}`,
                        position.discount ? t('moysklad.discount', { value: formatMoney(position.discount) }) : null,
                      ],
                      ' · ',
                    )}
                  </Text>
                </View>
              </View>
            ))}
          </View>
        )}

        {url ? (
          <PrimaryButton
            size="md"
            label={t('moysklad.openInMoySklad')}
            icon={ExternalLink}
            onPress={() => void openInMoySklad(url)}
            colorClassName="bg-zinc-200 dark:bg-zinc-800"
            textClassName="text-zinc-800 dark:text-zinc-50"
            iconColor={c.text}
            className="mt-2"
          />
        ) : null}
      </ScrollView>
    );
  };

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={name ? t('moysklad.orderNumber', { name }) : t('moysklad.order')} />
      <FeatureBoundary name="moysklad/order" onReset={() => void query.refetch()} resetKey={id} fullScreen>
        <AsyncState
          query={query}
          skeleton={<SkeletonList count={4} avatar={false} />}
          error={(error) =>
            isNotConnectedError(error) ? <NotConnected name={MOYSKLAD_NAME} message={errorMessage(error)} /> : null
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          {() => (query.data ? renderDetail(query.data) : null)}
        </AsyncState>
      </FeatureBoundary>
    </View>
  );
}

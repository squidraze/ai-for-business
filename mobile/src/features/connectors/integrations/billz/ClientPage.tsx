import { useLocalSearchParams } from 'expo-router';
import type { TFunction } from 'i18next';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Linking, RefreshControl, ScrollView, Text, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { Avatar } from '@/components/Avatar';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { SkeletonList } from '@/components/Skeleton';
import { errorMessage } from '@/lib/api';
import { formatMoney, formatPhone, fullDate, joinParts } from '@/lib/format';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { NotConnected, RowDivider } from '../../components';
import { isNotConnectedError } from '../../errors';
import type { BillzClientDetail } from './billz.api';
import { useBillzClient } from './billz.hooks';
import { BILLZ_NAME } from './components/BillzConnectorCard';
import { DebtCard } from './components/DebtCard';

type FieldRow = { key: string; label: string; value?: string | null; href?: string };

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string' && v.trim() !== '') : [];
}

function clientRows(d: BillzClientDetail, t: TFunction): FieldRow[] {
  const phones = strings(d.phones).map((p) => formatPhone(p));
  return [
    ...phones.map((phone, index) => ({
      key: `phone-${index}`,
      label: t('billz.fields.phone'),
      value: phone,
      href: `tel:${phone.replace(/[^\d+]/g, '')}`,
    })),
    { key: 'cashback', label: t('billz.fields.cashback'), value: formatMoney(d.balance) },
    { key: 'purchases', label: t('billz.fields.purchases'), value: formatMoney(d.purchase_amount) },
    { key: 'debt', label: t('billz.fields.debt'), value: d.debt_amount ? formatMoney(d.debt_amount) : '' },
    { key: 'average', label: t('billz.fields.averagePurchase'), value: formatMoney(d.average_purchase) },
    {
      key: 'visits',
      label: t('billz.fields.visits'),
      value: typeof d.visits_count === 'number' ? String(d.visits_count) : '',
    },
    { key: 'shop', label: t('billz.fields.shop'), value: d.registered_shop },
    { key: 'first', label: t('billz.fields.firstPurchase'), value: fullDate(d.first_purchase) },
    { key: 'last', label: t('billz.fields.lastPurchase'), value: fullDate(d.last_purchase) },
    { key: 'birthday', label: t('billz.fields.birthday'), value: d.birth_date },
    {
      key: 'groups',
      label: t('billz.fields.groups'),
      value: joinParts([...strings(d.groups), ...strings(d.tags)], ', '),
    },
  ];
}

/** One BILLZ customer: contacts, purchase stats, cashback, notes and debts. */
export function BillzClientPage() {
  const c = useColors();
  const { t } = useTranslation();
  const params = useLocalSearchParams<{ id: string }>();
  const id = typeof params.id === 'string' ? params.id : '';
  const [refreshing, setRefreshing] = useState(false);
  const query = useBillzClient(id);

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await query.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  const openLink = (href: string) => {
    Linking.openURL(href).catch(() => {});
  };

  const renderDetail = (d: BillzClientDetail) => {
    const name = d.name || t('billz.unnamedClient');
    const rows = clientRows(d, t).filter((row) => !!row.value);
    const notes = strings(d.notes);
    const debts = Array.isArray(d.debts) ? d.debts : [];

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
        <View className="flex-row items-center">
          <Avatar name={name} size={56} />
          <Text className={`ml-3 flex-1 text-[22px] font-bold ${LABEL_TEXT}`} selectable>
            {name}
          </Text>
        </View>

        {rows.length > 0 ? (
          <View className={`${CARD_SURFACE} px-4 py-1`}>
            {rows.map((row, index) => (
              <View key={row.key}>
                {index > 0 ? <RowDivider /> : null}
                <View className="flex-row items-start py-[11px]">
                  <Text className={`w-[130px] text-sm ${TERTIARY_LABEL_TEXT}`}>{row.label}</Text>
                  {row.href ? (
                    <Text
                      className="flex-1 text-right text-[15px] text-primary"
                      onPress={() => openLink(row.href as string)}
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
          </View>
        ) : null}

        {notes.length > 0 ? (
          <View className={`${CARD_SURFACE} px-4 py-3`}>
            <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('billz.fields.notes')}</Text>
            {notes.map((note, index) => (
              <Text key={index} className={`mt-1 text-[15px] leading-[21px] ${LABEL_TEXT}`} selectable>
                {note}
              </Text>
            ))}
          </View>
        ) : null}

        <Text className={`mt-2 text-[17px] font-bold ${LABEL_TEXT}`}>{t('billz.debts')}</Text>
        {d.debts_available === false ? (
          <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('billz.debtsNoPermission')}</Text>
        ) : debts.length === 0 ? (
          <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('billz.noDebts')}</Text>
        ) : (
          debts.map((debt, index) => <DebtCard key={debt.id ?? String(index)} debt={debt} />)
        )}
      </ScrollView>
    );
  };

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader title={query.data?.name || t('billz.client')} />
      <FeatureBoundary name="billz/client" onReset={() => void query.refetch()} resetKey={id} fullScreen>
        <AsyncState
          query={query}
          skeleton={<SkeletonList count={5} avatar={false} />}
          error={(error) =>
            isNotConnectedError(error) ? <NotConnected name={BILLZ_NAME} message={errorMessage(error)} /> : null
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

import { router, useLocalSearchParams } from 'expo-router';
import { ExternalLink } from 'lucide-react-native';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert, KeyboardAvoidingView, Platform, RefreshControl, ScrollView, Text, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { PrimaryButton } from '@/components/PrimaryButton';
import { SkeletonList } from '@/components/Skeleton';
import { errorMessage, parseApiError } from '@/lib/api';
import { formatMoney, formatPhone, fullDate } from '@/lib/format';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { ComposerBar, NotConnected, RowDivider } from '../../components';
import { isNotConnectedError } from '../../errors';
import { validationMessage } from '../../validation';
import type { RetailcrmCustomerDetail } from './retailcrm.api';
import { useAddRetailcrmNote, useRetailcrmCustomer } from './retailcrm.hooks';
import { openInRetailcrm } from './retailcrm.links';
import { checkNote, NOTE_MAX } from './retailcrm.validation';
import { FieldRows, mailHref, telHref } from './components/FieldRows';
import { NoteCard } from './components/NoteCard';
import { OrderRow } from './components/OrderRow';
import { RETAILCRM_NAME } from './components/RetailcrmConnectorCard';

/** One customer: contacts, totals, recent orders, notes and a box to add a note. */
export function RetailcrmCustomerPage() {
  const c = useColors();
  const { t } = useTranslation();
  const params = useLocalSearchParams<{ id: string }>();
  const id = typeof params.id === 'string' ? params.id : '';
  const query = useRetailcrmCustomer(id);
  const addNote = useAddRetailcrmNote(id);
  const [draft, setDraft] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [noteServerError, setNoteServerError] = useState<string | null>(null);
  const noteCheck = useMemo(() => checkNote(draft), [draft]);
  const noteError = noteServerError ?? (noteCheck.error && noteCheck.error !== 'required' ? noteCheck.error : null);

  const onDraftChange = (value: string) => {
    setDraft(value);
    setNoteServerError(null);
  };

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await query.refetch();
    } finally {
      setRefreshing(false);
    }
  };

  const send = async () => {
    if (noteCheck.error || noteServerError || addNote.isPending) return;
    try {
      await addNote.mutateAsync(noteCheck.value);
      setDraft('');
    } catch (e) {
      const fieldCode = parseApiError(e).fields.text;
      if (fieldCode) setNoteServerError(fieldCode);
      else Alert.alert(t('retailcrm.noteNotAdded'), errorMessage(e));
    }
  };

  const renderCustomer = (customer: RetailcrmCustomerDetail) => {
    const phones = Array.isArray(customer.phones) ? customer.phones.filter((p) => typeof p === 'string') : [];
    const notes = Array.isArray(customer.notes) ? customer.notes : [];
    const orders = Array.isArray(customer.orders) ? customer.orders : [];
    const ordersCount = typeof customer.orders_count === 'number' ? String(customer.orders_count) : null;
    const badges = [customer.vip ? t('retailcrm.vip') : null, customer.bad ? t('retailcrm.bad') : null].filter(
      (b): b is string => !!b,
    );

    return (
      <ScrollView
        contentContainerStyle={{ padding: 16, gap: 12, paddingBottom: 24 }}
        keyboardShouldPersistTaps="handled"
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={() => void onRefresh()}
            tintColor={c.primary}
            colors={[c.primary]}
          />
        }
      >
        {badges.length ? (
          <View className="flex-row gap-2">
            {badges.map((badge) => (
              <View key={badge} className="rounded-full bg-primary/15 px-2 py-0.5">
                <Text className="text-xs font-semibold text-primary">{badge}</Text>
              </View>
            ))}
          </View>
        ) : null}

        <FieldRows
          rows={[
            ...phones.map((phone, index) => ({
              key: `phone-${index}`,
              label: t('retailcrm.fields.phone'),
              value: formatPhone(phone),
              href: telHref(phone),
            })),
            {
              key: 'email',
              label: t('retailcrm.fields.email'),
              value: customer.email,
              href: mailHref(customer.email),
            },
            { key: 'orders', label: t('retailcrm.fields.ordersCount'), value: ordersCount },
            { key: 'total', label: t('retailcrm.fields.totalSpent'), value: formatMoney(customer.total_spent) },
            { key: 'average', label: t('retailcrm.fields.averageCheck'), value: formatMoney(customer.average_check) },
            { key: 'address', label: t('retailcrm.fields.address'), value: customer.address },
            { key: 'created', label: t('retailcrm.fields.customerSince'), value: fullDate(customer.created_at) },
            { key: 'site', label: t('retailcrm.fields.store'), value: customer.site },
          ]}
        />

        {customer.url ? (
          <PrimaryButton
            size="md"
            label={t('retailcrm.openInCrm')}
            icon={ExternalLink}
            onPress={() => void openInRetailcrm(customer.url, t('retailcrm.openFailed'))}
            colorClassName="bg-zinc-200 dark:bg-zinc-800"
            textClassName="text-zinc-800 dark:text-zinc-50"
            iconColor={c.text}
          />
        ) : null}

        <Text className={`mt-2 text-[17px] font-bold ${LABEL_TEXT}`}>{t('retailcrm.recentOrders')}</Text>
        {orders.length === 0 ? (
          <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('retailcrm.noCustomerOrders')}</Text>
        ) : (
          <View className={`${CARD_SURFACE} overflow-hidden`}>
            {orders.map((order, index) => (
              <View key={order.id}>
                {index > 0 ? <RowDivider inset={16} /> : null}
                <OrderRow
                  order={order}
                  onPress={() => router.push({ pathname: '/retailcrm/orders/[id]', params: { id: order.id } })}
                />
              </View>
            ))}
          </View>
        )}

        <Text className={`mt-2 text-[17px] font-bold ${LABEL_TEXT}`}>
          {notes.length ? t('retailcrm.notesCount', { count: notes.length }) : t('retailcrm.notes')}
        </Text>
        {notes.length === 0 ? (
          <Text className={`text-sm ${TERTIARY_LABEL_TEXT}`}>{t('retailcrm.noNotes')}</Text>
        ) : (
          notes.map((note) => <NoteCard key={note.id} note={note} />)
        )}
      </ScrollView>
    );
  };

  return (
    <KeyboardAvoidingView
      style={{ flex: 1, backgroundColor: c.bg }}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
    >
      <PageHeader title={query.data?.name || t('retailcrm.customer')} />
      <FeatureBoundary name="retailcrm/customer" onReset={() => void query.refetch()} resetKey={id} fullScreen>
        <AsyncState
          query={query}
          skeleton={<SkeletonList count={5} avatar={false} />}
          error={(error) =>
            isNotConnectedError(error) ? <NotConnected name={RETAILCRM_NAME} message={errorMessage(error)} /> : null
          }
          refreshing={refreshing}
          onRefresh={() => void onRefresh()}
        >
          {() => (query.data ? renderCustomer(query.data) : null)}
        </AsyncState>
      </FeatureBoundary>
      {query.data ? (
        <ComposerBar
          value={draft}
          onChangeText={onDraftChange}
          onSend={() => void send()}
          sending={addNote.isPending}
          placeholder={t('retailcrm.notePlaceholder')}
          error={validationMessage(t, noteError)}
          maxLength={NOTE_MAX + 16}
        />
      ) : null}
    </KeyboardAvoidingView>
  );
}

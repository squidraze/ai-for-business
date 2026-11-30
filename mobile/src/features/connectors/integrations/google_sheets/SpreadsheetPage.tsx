import { useLocalSearchParams } from 'expo-router';
import * as WebBrowser from 'expo-web-browser';
import { ChevronDown, ExternalLink, Link2Off, Table2 } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Alert, Linking, TouchableOpacity, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { PageHeader } from '@/components/PageHeader';
import { PagerTabsView, type PagerTab } from '@/components/PagerTabs';
import { PickerSheet } from '@/components/PickerSheet';
import { PrimaryButton } from '@/components/PrimaryButton';
import { EmptyView } from '@/components/StateView';
import { errorMessage } from '@/lib/api';
import { useLabelColors } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { NotConnected } from '../../components';
import { isNotConnectedError } from '../../errors';
import { GOOGLE_SHEETS_NAME } from './components/GoogleSheetsConnectorCard';
import { GridSkeleton, SheetPreview } from './components/SheetPreview';
import type { SheetTab } from './google_sheets.api';
import { useSpreadsheet } from './google_sheets.hooks';
import { isValidSheetName, isValidSpreadsheetId } from './google_sheets.validation';

/** Up to this many tabs fit the segmented pager; more are picked from a PickerSheet. */
const MAX_PAGER_TABS = 3;

/** One spreadsheet: its tabs and a read-only preview of the first rows of the selected tab. */
export function GoogleSheetsSpreadsheetPage() {
  const c = useColors();
  const labelColors = useLabelColors();
  const { t } = useTranslation();
  const params = useLocalSearchParams<{ spreadsheetId: string; name?: string }>();
  const id = (params.spreadsheetId ?? '').trim();
  const validId = isValidSpreadsheetId(id);
  const query = useSpreadsheet(id);
  const title = query.data?.title || params.name || GOOGLE_SHEETS_NAME;
  const url = query.data?.url;
  // chart-only tabs (OBJECT) have no cells to show; a title the backend would refuse can't be previewed
  const tabs = (query.data?.sheets ?? []).filter((sheet) => sheet.type !== 'OBJECT' && isValidSheetName(sheet.title));

  const openInSheets = async (link: string) => {
    try {
      await WebBrowser.openBrowserAsync(link);
    } catch {
      Linking.openURL(link).catch((e) => Alert.alert(GOOGLE_SHEETS_NAME, errorMessage(e, t('sheets.openFailed'))));
    }
  };

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <PageHeader
        title={title}
        action={
          url ? (
            <TouchableOpacity
              onPress={() => void openInSheets(url)}
              hitSlop={10}
              accessibilityRole="button"
              accessibilityLabel={t('sheets.openInSheets')}
            >
              <ExternalLink size={24} color={labelColors.label} />
            </TouchableOpacity>
          ) : undefined
        }
      />
      {!validId ? (
        // a broken link or deep link: the query is disabled, so say so instead of an endless skeleton
        <EmptyView icon={Link2Off} title={t('sheets.invalidLink')} description={t('sheets.invalidLinkText')} />
      ) : (
        <FeatureBoundary name="google_sheets/spreadsheet" onReset={() => void query.refetch()} resetKey={id} fullScreen>
          <AsyncState
            query={query}
            isEmpty={tabs.length === 0}
            skeleton={<GridSkeleton />}
            empty={<EmptyView icon={Table2} title={t('sheets.noTabs')} />}
            error={(error) =>
              isNotConnectedError(error) ? (
                <NotConnected name={GOOGLE_SHEETS_NAME} message={errorMessage(error)} />
              ) : null
            }
            refreshing={query.isRefetching}
            onRefresh={() => void query.refetch()}
          >
            {() => <Tabs spreadsheetId={id} tabs={tabs} refetch={query.refetch} />}
          </AsyncState>
        </FeatureBoundary>
      )}
    </View>
  );
}

function Tabs({
  spreadsheetId,
  tabs,
  refetch,
}: {
  spreadsheetId: string;
  tabs: SheetTab[];
  refetch: () => Promise<unknown>;
}) {
  const [index, setIndex] = useState(0);
  const active = Math.max(0, Math.min(index, tabs.length - 1));
  const current = tabs[active];
  if (!current) return null;

  if (tabs.length === 1) return <SheetPreview spreadsheetId={spreadsheetId} sheet={current.title} onRefresh={refetch} />;

  if (tabs.length <= MAX_PAGER_TABS) {
    const pagerTabs: PagerTab[] = tabs.map((tab) => ({ id: tab.title, label: tab.title }));
    return (
      <PagerTabsView
        tabs={pagerTabs}
        activeIndex={active}
        onIndexChange={setIndex}
        tabsContainerClassName="px-3.5 pb-2"
        renderPage={(tab) => <SheetPreview spreadsheetId={spreadsheetId} sheet={tab.id} onRefresh={refetch} />}
      />
    );
  }

  return <ManyTabs spreadsheetId={spreadsheetId} tabs={tabs} active={active} onSelect={setIndex} refetch={refetch} />;
}

/** Too many tabs for the pager: the current tab's name opens a PickerSheet with all of them. */
function ManyTabs({
  spreadsheetId,
  tabs,
  active,
  onSelect,
  refetch,
}: {
  spreadsheetId: string;
  tabs: SheetTab[];
  active: number;
  onSelect: (index: number) => void;
  refetch: () => Promise<unknown>;
}) {
  const { t } = useTranslation();
  const labelColors = useLabelColors();
  const [pickerOpen, setPickerOpen] = useState(false);
  const current = tabs[active];
  if (!current) return null;
  return (
    <View style={{ flex: 1 }}>
      <View className="px-3.5 pb-2">
        <PrimaryButton
          size="xs"
          label={current.title}
          icon={ChevronDown}
          onPress={() => setPickerOpen(true)}
          colorClassName="border border-transparent bg-zinc-100 dark:border-zinc-800 dark:bg-zinc-900"
          textClassName="text-zinc-900 dark:text-zinc-50"
          iconColor={labelColors.label}
        />
      </View>
      <SheetPreview key={current.title} spreadsheetId={spreadsheetId} sheet={current.title} onRefresh={refetch} />
      <PickerSheet
        isOpen={pickerOpen}
        onClose={() => setPickerOpen(false)}
        title={t('sheets.pickTab')}
        options={tabs.map((tab, index) => ({ id: String(index), label: tab.title }))}
        selectedId={String(active)}
        onSelect={(id) => onSelect(Number(id))}
      />
    </View>
  );
}

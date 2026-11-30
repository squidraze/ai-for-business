import { Table2 } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RefreshControl, ScrollView, Text, View } from 'react-native';

import { AsyncState } from '@/components/AsyncState';
import { FeatureBoundary } from '@/components/FeatureBoundary';
import { Skeleton } from '@/components/Skeleton';
import { EmptyView } from '@/components/StateView';
import { errorMessage } from '@/lib/api';
import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import { NotConnected } from '../../../../components';
import { isNotConnectedError } from '../../../../errors';
import type { SheetPreviewData } from '../../google_sheets.api';
import { PREVIEW_ROWS, useSheetPreview } from '../../google_sheets.hooks';
import { cellText, columnLetter } from '../../sheetColumns';
import { GOOGLE_SHEETS_NAME } from '../GoogleSheetsConnectorCard';

const CELL_WIDTH = 132;
const ROW_NUMBER_WIDTH = 44;
const HEADER_FILL = 'bg-zinc-50 dark:bg-zinc-800';
const GRID_BORDER = 'border-zinc-200 dark:border-zinc-800';

/**
 * Read-only preview of the first rows of one tab: a grid that scrolls both ways,
 * with column letters and row numbers like in Sheets. Pull to refresh re-reads
 * the rows (and whatever `onRefresh` adds, e.g. the tab list).
 */
export function SheetPreview({
  spreadsheetId,
  sheet,
  onRefresh,
}: {
  spreadsheetId: string;
  /** Tab title. */
  sheet: string;
  /** Extra refetch to run with the pull-to-refresh. */
  onRefresh?: () => Promise<unknown>;
}) {
  const c = useColors();
  const { t } = useTranslation();
  const [refreshing, setRefreshing] = useState(false);
  const query = useSheetPreview(spreadsheetId, sheet);
  const rows = query.data?.items ?? [];

  const refresh = async () => {
    setRefreshing(true);
    try {
      await Promise.all([query.refetch(), onRefresh?.()]);
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <FeatureBoundary
      name="google_sheets/preview"
      onReset={() => void query.refetch()}
      resetKey={`${spreadsheetId}/${sheet}`}
      fullScreen
    >
      <AsyncState
        query={query}
        isEmpty={rows.length === 0}
        skeleton={<GridSkeleton />}
        empty={<EmptyView icon={Table2} title={t('sheets.emptySheet')} description={t('sheets.emptySheetText')} />}
        error={(error) =>
          isNotConnectedError(error) ? <NotConnected name={GOOGLE_SHEETS_NAME} message={errorMessage(error)} /> : null
        }
        refreshing={refreshing}
        onRefresh={() => void refresh()}
      >
        {() => (
          <ScrollView
            contentContainerStyle={{ padding: 14, paddingBottom: 32 }}
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={() => void refresh()}
                tintColor={c.primary}
                colors={[c.primary]}
              />
            }
          >
            {query.data ? <Grid data={query.data} /> : null}
            {rows.length >= PREVIEW_ROWS ? (
              <Text className={`mt-3 text-center text-[13px] ${TERTIARY_LABEL_TEXT}`}>
                {t('sheets.previewLimit', { rows: PREVIEW_ROWS })}
              </Text>
            ) : null}
          </ScrollView>
        )}
      </AsyncState>
    </FeatureBoundary>
  );
}

function Grid({ data }: { data: SheetPreviewData }) {
  const rows = data.items;
  const width = Math.max(data.column_count, ...rows.map((row) => row.length), 1);
  const columns = Array.from({ length: width }, (_, index) => index);

  return (
    <View className={`${CARD_SURFACE} overflow-hidden`}>
      <ScrollView horizontal showsHorizontalScrollIndicator>
        <View>
          <View className={`flex-row border-b ${GRID_BORDER} ${HEADER_FILL}`}>
            <HeaderCell label="" width={ROW_NUMBER_WIDTH} />
            {columns.map((col) => (
              <HeaderCell key={col} label={columnLetter(col)} width={CELL_WIDTH} />
            ))}
          </View>
          {rows.map((row, rowIndex) => (
            <View
              key={rowIndex}
              className={`flex-row ${rowIndex < rows.length - 1 ? `border-b ${GRID_BORDER}` : ''}`}
            >
              <View
                className={`items-center justify-center border-r ${GRID_BORDER} ${HEADER_FILL}`}
                style={{ width: ROW_NUMBER_WIDTH }}
              >
                <Text className={`text-xs ${TERTIARY_LABEL_TEXT}`}>{rowIndex + 1}</Text>
              </View>
              {columns.map((col) => (
                <View
                  key={col}
                  className={`justify-center px-2 py-2 ${col < width - 1 ? `border-r ${GRID_BORDER}` : ''}`}
                  style={{ width: CELL_WIDTH }}
                >
                  <Text
                    className={`text-[13px] ${LABEL_TEXT} ${rowIndex === 0 ? 'font-semibold' : ''}`}
                    numberOfLines={2}
                    selectable
                  >
                    {cellText(row[col])}
                  </Text>
                </View>
              ))}
            </View>
          ))}
        </View>
      </ScrollView>
    </View>
  );
}

function HeaderCell({ label, width }: { label: string; width: number }) {
  return (
    <View className={`items-center justify-center border-r ${GRID_BORDER} py-1.5`} style={{ width }}>
      <Text className={`text-xs font-semibold ${TERTIARY_LABEL_TEXT}`}>{label}</Text>
    </View>
  );
}

/** Loading placeholder shaped like the grid. */
export function GridSkeleton({ rows = 10, columns = 3 }: { rows?: number; columns?: number }) {
  return (
    <View className="p-3.5" accessibilityRole="progressbar" accessibilityState={{ busy: true }}>
      <View className={`${CARD_SURFACE} overflow-hidden p-3`}>
        {Array.from({ length: rows }).map((_, row) => (
          <View key={row} className="flex-row" style={{ gap: 10, marginTop: row === 0 ? 0 : 12 }}>
            <Skeleton width={24} height={12} />
            {Array.from({ length: columns }).map((__, col) => (
              <View key={col} style={{ flex: 1 }}>
                <Skeleton width={row === 0 ? '70%' : `${50 + ((row * 7 + col * 13) % 45)}%`} height={12} />
              </View>
            ))}
          </View>
        ))}
      </View>
    </View>
  );
}

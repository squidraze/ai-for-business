import { FileSpreadsheet } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { Text, TouchableOpacity, View } from 'react-native';

import { joinParts, relativeTime } from '@/lib/format';
import { LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';
import { useColors } from '@/lib/theme';

import type { Spreadsheet } from '../../google_sheets.api';

/** One spreadsheet in the list: icon, name, owner and when it was last modified. */
export function SpreadsheetRow({ spreadsheet, onPress }: { spreadsheet: Spreadsheet; onPress: () => void }) {
  const c = useColors();
  const { t } = useTranslation();
  const modified = relativeTime(spreadsheet.modified_time);
  const meta = joinParts([spreadsheet.owner, modified ? t('sheets.modified', { time: modified }) : null], ' · ');

  return (
    <TouchableOpacity activeOpacity={0.6} className="flex-row items-center px-3.5 py-3" onPress={onPress}>
      <View className="h-11 w-11 items-center justify-center rounded-xl bg-green-500/15">
        <FileSpreadsheet size={22} color={c.success} />
      </View>
      <View className="ml-3 flex-1">
        <Text className={`text-[15px] font-semibold ${LABEL_TEXT}`} numberOfLines={1}>
          {spreadsheet.name || t('sheets.untitled')}
        </Text>
        {meta ? (
          <Text className={`mt-0.5 text-[13px] ${TERTIARY_LABEL_TEXT}`} numberOfLines={1}>
            {meta}
          </Text>
        ) : null}
      </View>
    </TouchableOpacity>
  );
}

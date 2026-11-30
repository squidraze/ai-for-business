import { useTranslation } from 'react-i18next';
import { Text } from 'react-native';

import { useColors } from '@/lib/theme';

/** A field error code (`validation.<code>`) as a small line under the field, in both themes. */
export function FieldError({ code, className = 'mt-1 px-1' }: { code: string | null | undefined; className?: string }) {
  const c = useColors();
  const { t } = useTranslation();
  if (!code) return null;
  return (
    <Text className={`${className} text-[13px]`} style={{ color: c.danger }} accessibilityLiveRegion="polite">
      {t(`validation.${code}`, { defaultValue: t('validation.invalid') })}
    </Text>
  );
}

import { Text } from 'react-native';

import { useColors } from '@/lib/theme';

export interface FieldErrorProps {
  /** Already translated message; nothing is rendered when it is empty. */
  message: string | null | undefined;
  /** Layout-only classes (outer spacing). Size, colour and padding are fixed. */
  className?: string;
}

/**
 * The one look for a field's inline error: a small danger-coloured line under the field,
 * in both themes, announced to screen readers. `AppTextInput`, `WebhookField` and
 * `ComposerBar` render it from their `error` prop; use it directly only under inputs that
 * have no such prop (e.g. `SearchInput`).
 */
export function FieldError({ message, className = 'mt-1' }: FieldErrorProps) {
  const c = useColors();
  if (!message) return null;
  return (
    <Text
      accessibilityRole="alert"
      accessibilityLiveRegion="polite"
      className={`${className} px-1 text-[13px]`}
      style={{ color: c.danger }}
    >
      {message}
    </Text>
  );
}

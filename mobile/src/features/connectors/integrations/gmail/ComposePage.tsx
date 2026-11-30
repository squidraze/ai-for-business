import { router } from 'expo-router';
import { Send } from 'lucide-react-native';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityIndicator, Alert, TouchableOpacity, View } from 'react-native';

import { AppTextInput } from '@/components/AppTextInput';
import { KeyboardAwareForm, KeyboardTarget } from '@/components/KeyboardAwareForm';
import { PageHeader } from '@/components/PageHeader';
import { PrimaryButton } from '@/components/PrimaryButton';
import { errorMessage, parseApiError } from '@/lib/api';
import { useColors } from '@/lib/theme';

import { FieldError } from './components/FieldError';
import { useGmailSend } from './gmail.hooks';
import {
  GMAIL_ADDRESS_FIELD_MAX,
  GMAIL_SUBJECT_MAX,
  gmailServerErrors,
  validateGmailCompose,
  type GmailComposeValues,
} from './gmail.validation';

type Field = keyof GmailComposeValues;
const EMPTY: GmailComposeValues = { to: '', cc: '', bcc: '', subject: '', body: '' };

/** A new email: to, cc, bcc, subject, body. Rules mirror the server (gmail.validation.ts). */
export function GmailComposePage() {
  const c = useColors();
  const { t } = useTranslation();
  const [values, setValues] = useState<GmailComposeValues>(EMPTY);
  // a field shows its error once left (or after a send attempt), not while the first letters are typed
  const [touched, setTouched] = useState<Partial<Record<Field, boolean>>>({});
  const [serverErrors, setServerErrors] = useState<Partial<Record<Field, string>>>({});
  const sendMail = useGmailSend();
  const sending = sendMail.isPending;

  const errors = validateGmailCompose(values);
  const isValid = Object.values(errors).every((e) => !e);
  const canSend = isValid && !sending;

  const errorFor = (field: Field) => serverErrors[field] ?? (touched[field] ? errors[field] : null);

  const change = (field: Field) => (text: string) => {
    setValues((v) => ({ ...v, [field]: text }));
    setServerErrors((e) => (e[field] ? { ...e, [field]: undefined } : e));
  };
  const blur = (field: Field) => () => setTouched((s) => ({ ...s, [field]: true }));

  const send = async () => {
    if (!canSend) {
      setTouched({ to: true, cc: true, bcc: true, subject: true, body: true });
      return;
    }
    try {
      await sendMail.mutateAsync({
        to: values.to.trim(),
        subject: values.subject.trim(),
        body: values.body,
        ...(values.cc.trim() ? { cc: values.cc.trim() } : {}),
        ...(values.bcc.trim() ? { bcc: values.bcc.trim() } : {}),
      });
      router.back();
    } catch (e) {
      const fields = gmailServerErrors(parseApiError(e).fields);
      if (Object.keys(fields).length) {
        setServerErrors(fields);
        return;
      }
      Alert.alert(t('gmail.notSent'), errorMessage(e));
    }
  };

  const headerAction = sending ? (
    <ActivityIndicator color={c.primary} />
  ) : (
    <TouchableOpacity
      onPress={() => void send()}
      disabled={!canSend}
      hitSlop={10}
      accessibilityRole="button"
      accessibilityLabel={t('gmail.send')}
      style={{ opacity: canSend ? 1 : 0.4 }}
    >
      <Send size={24} color={c.primary} />
    </TouchableOpacity>
  );

  return (
    <View style={{ flex: 1, backgroundColor: c.bg }}>
      <KeyboardAwareForm
        header={<PageHeader title={t('gmail.newEmail.title')} action={headerAction} />}
        contentContainerStyle={{ padding: 16, gap: 12 }}
      >
        <View>
          <AppTextInput
            label={t('gmail.newEmail.to')}
            value={values.to}
            onChangeText={change('to')}
            onBlur={blur('to')}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="email-address"
            autoFocus
            maxLength={GMAIL_ADDRESS_FIELD_MAX}
            placeholder={t('gmail.newEmail.toPlaceholder')}
          />
          <FieldError code={errorFor('to')} />
        </View>
        <View>
          <AppTextInput
            label={t('gmail.newEmail.cc')}
            value={values.cc}
            onChangeText={change('cc')}
            onBlur={blur('cc')}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="email-address"
            maxLength={GMAIL_ADDRESS_FIELD_MAX}
          />
          <FieldError code={errorFor('cc')} />
        </View>
        <View>
          <AppTextInput
            label={t('gmail.newEmail.bcc')}
            value={values.bcc}
            onChangeText={change('bcc')}
            onBlur={blur('bcc')}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="email-address"
            maxLength={GMAIL_ADDRESS_FIELD_MAX}
          />
          <FieldError code={errorFor('bcc')} />
        </View>
        <View>
          <AppTextInput
            label={t('gmail.newEmail.subject')}
            value={values.subject}
            onChangeText={change('subject')}
            onBlur={blur('subject')}
            maxLength={GMAIL_SUBJECT_MAX}
          />
          <FieldError code={errorFor('subject')} />
        </View>
        <View>
          <AppTextInput
            label={t('gmail.newEmail.body')}
            value={values.body}
            onChangeText={change('body')}
            onBlur={blur('body')}
            multiline
            placeholder={t('gmail.newEmail.bodyPlaceholder')}
          />
          <FieldError code={errorFor('body')} />
        </View>
        <KeyboardTarget>
          <PrimaryButton
            size="base"
            label={t('gmail.send')}
            icon={Send}
            onPress={() => void send()}
            disabled={!canSend}
            loading={sending}
          />
        </KeyboardTarget>
      </KeyboardAwareForm>
    </View>
  );
}

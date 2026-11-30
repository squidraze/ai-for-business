import { Clock, Crown, MessageCircle, ShieldCheck, type LucideIcon } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { CARD_SURFACE, LABEL_TEXT, useLabelColors } from '@/lib/screen';

/** What the bot can and can't see, and the approval promise. */
export function BotFacts() {
  const { t } = useTranslation();
  const labels = useLabelColors();
  const facts: { icon: LucideIcon; text: string }[] = [
    { icon: MessageCircle, text: t('telegramBot.connect.factPrivate') },
    { icon: Clock, text: t('telegramBot.connect.factFromNow') },
    { icon: ShieldCheck, text: t('telegramBot.connect.factApproval') },
    { icon: Crown, text: t('telegramBot.connect.factNoPremium') },
  ];

  return (
    <View className={`${CARD_SURFACE} p-4`}>
      {facts.map(({ icon: Icon, text }, index) => (
        <View key={text} className={`flex-row items-start ${index > 0 ? 'mt-3' : ''}`}>
          <Icon size={18} color={labels.secondary} style={{ marginTop: 2 }} />
          <Text className={`ml-3 flex-1 text-[15px] leading-[21px] ${LABEL_TEXT}`}>{text}</Text>
        </View>
      ))}
    </View>
  );
}

import { Check } from 'lucide-react-native';
import { useTranslation } from 'react-i18next';
import { Text, View } from 'react-native';

import { CARD_SURFACE, LABEL_TEXT, TERTIARY_LABEL_TEXT } from '@/lib/screen';

/**
 * The three setup steps: open the bot and press Start → Telegram Business →
 * Chatbots → add the bot with the right to reply. The first `done` steps are ticked.
 */
export function SetupSteps({ botUsername, done = 0 }: { botUsername: string | null; done?: number }) {
  const { t } = useTranslation();
  const bot = botUsername ? `@${botUsername.replace(/^@/, '')}` : t('telegramBot.connect.ourBot');
  const steps = [
    t('telegramBot.connect.step1'),
    t('telegramBot.connect.step2'),
    t('telegramBot.connect.step3', { bot }),
  ];

  return (
    <View className={`${CARD_SURFACE} p-4`}>
      <Text className={`mb-2 text-base font-semibold ${LABEL_TEXT}`}>{t('telegramBot.connect.stepsTitle')}</Text>
      {steps.map((step, index) => {
        const isDone = index < done;
        return (
          <View key={step} className="mt-2 flex-row items-start">
            <View
              className={`mr-3 h-6 w-6 items-center justify-center rounded-full ${
                isDone ? 'bg-green-500' : 'bg-primary'
              }`}
            >
              {isDone ? (
                <Check size={14} color="#fff" />
              ) : (
                <Text className="text-xs font-bold text-white">{index + 1}</Text>
              )}
            </View>
            <Text
              className={`flex-1 text-[15px] leading-6 ${isDone ? `${TERTIARY_LABEL_TEXT} line-through` : LABEL_TEXT}`}
            >
              {step}
            </Text>
          </View>
        );
      })}
    </View>
  );
}

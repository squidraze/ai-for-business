import { fireEvent, render, screen } from '@testing-library/react-native';

import i18n from '@/lib/i18n';

import { ComposerBar } from './ComposerBar';

jest.mock('react-native-safe-area-context', () => require('react-native-safe-area-context/jest/mock').default);

const send = () => screen.getByRole('button', { name: i18n.t('connectors.send') });

describe('ComposerBar', () => {
  it('disables Send on a blank draft', async () => {
    await render(<ComposerBar value="  " onChangeText={() => {}} onSend={() => {}} />);
    expect(send()).toBeDisabled();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('sends a non-blank draft', async () => {
    const onSend = jest.fn();
    await render(<ComposerBar value="hi" onChangeText={() => {}} onSend={onSend} />);
    await fireEvent.press(send());
    expect(onSend).toHaveBeenCalledTimes(1);
  });

  it('shows the error and keeps Send disabled while it is set', async () => {
    const onSend = jest.fn();
    await render(<ComposerBar value="hi" onChangeText={() => {}} onSend={onSend} error="Too long." />);
    expect(screen.getByRole('alert')).toHaveTextContent('Too long.');
    expect(send()).toBeDisabled();
    await fireEvent.press(send());
    expect(onSend).not.toHaveBeenCalled();
  });

  it('passes maxLength to the field', async () => {
    await render(<ComposerBar value="" onChangeText={() => {}} onSend={() => {}} placeholder="Message" maxLength={10} />);
    expect(screen.getByPlaceholderText('Message').props.maxLength).toBe(10);
  });
});

import { fireEvent, render, screen } from '@testing-library/react-native';

import i18n from '@/lib/i18n';

import { WebhookField } from './WebhookField';

const connect = () => screen.getByRole('button', { name: i18n.t('connectors.connect') });

describe('WebhookField', () => {
  it('renders the steps and enables Connect once the field is not blank (default rule)', async () => {
    const { rerender } = await render(
      <WebhookField steps={['Open settings']} value="" onChangeText={() => {}} onSubmit={() => {}} placeholder="URL" />,
    );
    expect(screen.getByText('Open settings')).toBeOnTheScreen();
    expect(connect()).toBeDisabled();
    await rerender(
      <WebhookField steps={[]} value="https://x" onChangeText={() => {}} onSubmit={() => {}} placeholder="URL" />,
    );
    expect(connect()).toBeEnabled();
  });

  it('follows canSubmit and shows the error under the field', async () => {
    const onSubmit = jest.fn();
    await render(
      <WebhookField
        steps={[]}
        value="bad"
        onChangeText={() => {}}
        onSubmit={onSubmit}
        error="Check this field."
        canSubmit={false}
        placeholder="Key"
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('Check this field.');
    expect(connect()).toBeDisabled();
  });

  it('defaults to a URL keyboard with autofill off and takes overrides', async () => {
    const { rerender } = await render(
      <WebhookField steps={[]} value="" onChangeText={() => {}} onSubmit={() => {}} placeholder="URL" />,
    );
    let input = screen.getByPlaceholderText('URL');
    expect(input.props.keyboardType).toBe('url');
    expect(input.props.autoComplete).toBe('off');
    await rerender(
      <WebhookField
        steps={[]}
        value=""
        onChangeText={() => {}}
        onSubmit={() => {}}
        placeholder="URL"
        keyboardType="default"
        textContentType="none"
        secureTextEntry
        maxLength={42}
      />,
    );
    input = screen.getByPlaceholderText('URL');
    expect(input.props.keyboardType).toBe('default');
    expect(input.props.secureTextEntry).toBe(true);
    expect(input.props.maxLength).toBe(42);
  });

  it('submits from the keyboard', async () => {
    const onSubmit = jest.fn();
    await render(<WebhookField steps={[]} value="x" onChangeText={() => {}} onSubmit={onSubmit} placeholder="URL" />);
    await fireEvent(screen.getByPlaceholderText('URL'), 'submitEditing');
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });
});

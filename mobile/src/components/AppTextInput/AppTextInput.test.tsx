import { render, screen } from '@testing-library/react-native';

import { AppTextInput } from './AppTextInput';

describe('AppTextInput error', () => {
  it('shows nothing under the field without an error', async () => {
    await render(<AppTextInput label="Email" value="" />);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('shows the error under the field, announced and as the field hint', async () => {
    await render(<AppTextInput label="Email" value="x" error="Enter a valid email address." />);
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a valid email address.');
    expect(screen.getByLabelText('Email').props.accessibilityHint).toBe('Enter a valid email address.');
  });

  it('keeps a caller hint when there is no error', async () => {
    await render(<AppTextInput label="Email" value="" accessibilityHint="Your work email" error={null} />);
    expect(screen.getByLabelText('Email').props.accessibilityHint).toBe('Your work email');
  });
});

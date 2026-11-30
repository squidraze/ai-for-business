import { render, screen } from '@testing-library/react-native';

import { FieldError } from './FieldError';

describe('FieldError', () => {
  it.each([null, undefined, ''])('renders nothing for %j', async (message) => {
    await render(<FieldError message={message} />);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('renders the message as an alert', async () => {
    await render(<FieldError message="Too long." />);
    expect(screen.getByRole('alert')).toHaveTextContent('Too long.');
  });
});

import { fireEvent, render, screen } from '@testing-library/react-native';
import { Mail } from 'lucide-react-native';
import { Text } from 'react-native';

import { CenterView, EmptyView, ErrorView, LoadingView } from './StateView';

describe('ErrorView', () => {
  it('shows the translated default title, the message and a Retry button that calls onRetry', async () => {
    const onRetry = jest.fn();
    await render(<ErrorView message="Boom" onRetry={onRetry} />);
    expect(screen.getByText("Couldn't load")).toBeOnTheScreen();
    expect(screen.getByText('Boom')).toBeOnTheScreen();
    await fireEvent.press(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('uses a custom title', async () => {
    await render(<ErrorView title="Telegram is down" message="x" onRetry={() => {}} />);
    expect(screen.getByText('Telegram is down')).toBeOnTheScreen();
    expect(screen.queryByText("Couldn't load")).not.toBeOnTheScreen();
  });

  it('has no Retry button without onRetry', async () => {
    await render(<ErrorView message="Boom" />);
    expect(screen.queryByRole('button')).not.toBeOnTheScreen();
  });
});

describe('EmptyView', () => {
  it('renders title, description and an action', async () => {
    await render(
      <EmptyView icon={Mail} title="No mail" description="Your inbox is empty">
        <Text>Compose</Text>
      </EmptyView>,
    );
    expect(screen.getByText('No mail')).toBeOnTheScreen();
    expect(screen.getByText('Your inbox is empty')).toBeOnTheScreen();
    expect(screen.getByText('Compose')).toBeOnTheScreen();
  });

  it('omits the description when not given', async () => {
    await render(<EmptyView icon={Mail} title="No mail" />);
    expect(screen.getByText('No mail')).toBeOnTheScreen();
    expect(screen.queryByText('Your inbox is empty')).not.toBeOnTheScreen();
  });
});

describe('LoadingView / CenterView', () => {
  it('renders a spinner and children', async () => {
    await render(
      <CenterView>
        <Text>inside</Text>
      </CenterView>,
    );
    expect(screen.getByText('inside')).toBeOnTheScreen();
    await render(<LoadingView />);
    expect(screen.toJSON()).toBeTruthy();
  });
});

import { createRef } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, test, vi } from 'vitest';
import type { Model } from '../src/api/types';
import { Composer } from '../src/components/Composer';
import { ContextMeter } from '../src/components/ContextMeter';
import { ErrorBanner } from '../src/components/ErrorBanner';
import { GoalEditor } from '../src/components/GoalEditor';
import { ThinkingControl } from '../src/components/ThinkingControl';

const toggleModel: Model = {
  id: 'toggle:1b',
  name: 'toggle:1b',
  display_name: 'Toggle One',
  thinking: { type: 'toggle' },
};

function composerProps(overrides: Partial<React.ComponentProps<typeof Composer>> = {}) {
  return {
    input: 'A question',
    sending: false,
    busy: false,
    topicReady: true,
    follow: true,
    hasMessages: true,
    selectedCount: 0,
    extraSearch: false,
    extraSearchAvailable: true,
    activeModel: toggleModel,
    modelError: '',
    meter: { limit: 8192, used: 1200, percent: 15, label: '' },
    bottomRef: createRef<HTMLDivElement>(),
    thinkValue: () => false,
    onInputChange: vi.fn(),
    onSend: vi.fn((event: React.FormEvent) => event.preventDefault()),
    onStop: vi.fn(),
    onFollowLatest: vi.fn(),
    onOpenFiles: vi.fn(),
    onOpenSettings: vi.fn(),
    onThinkChange: vi.fn(),
    onRetryConnection: vi.fn(),
    onExtraSearchChange: vi.fn(),
    ...overrides,
  };
}

describe('Composer', () => {
  test('Enter submits, while Shift+Enter and IME composition do not', () => {
    const props = composerProps();
    render(<Composer {...props} />);
    const message = screen.getByRole('textbox', { name: 'Message' });

    fireEvent.keyDown(message, { key: 'Enter', shiftKey: true });
    fireEvent.keyDown(message, { key: 'Enter', isComposing: true });
    expect(props.onSend).not.toHaveBeenCalled();

    fireEvent.keyDown(message, { key: 'Enter' });
    expect(props.onSend).toHaveBeenCalledTimes(1);
  });

  test.each([
    ['the message is blank', { input: '   ' }],
    ['no model is available', { activeModel: undefined }],
    ['another action is running', { busy: true }],
    ['the topic is not ready', { topicReady: false }],
  ])('Send is disabled when %s', (_label, overrides) => {
    render(<Composer {...composerProps(overrides)} />);
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled();
  });

  test('busy and unready states lock the message field', () => {
    const { rerender } = render(<Composer {...composerProps({ busy: true })} />);
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Current model: Toggle One' })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: 'Allow extra search' })).toBeDisabled();
    rerender(<Composer {...composerProps({ topicReady: false })} />);
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled();
    rerender(<Composer {...composerProps()} />);
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled();
  });

  test('while sending, Stop replaces Send and stops without submitting', async () => {
    const props = composerProps({ sending: true, busy: true });
    const user = userEvent.setup();
    render(<Composer {...props} />);

    expect(screen.queryByRole('button', { name: 'Send message' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Stop response' }));

    expect(props.onStop).toHaveBeenCalledTimes(1);
    expect(props.onSend).not.toHaveBeenCalled();
  });

  test('without a model it asks the user to choose one in settings', async () => {
    const props = composerProps({ activeModel: undefined, input: '' });
    const user = userEvent.setup();
    render(<Composer {...props} />);

    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveAttribute(
      'placeholder',
      'Choose an available model in settings to start…',
    );
    await user.click(screen.getByRole('button', { name: 'Choose model in settings' }));
    expect(props.onOpenSettings).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Standard response')).toBeInTheDocument();
  });

  test('shows model connection errors with a retry that is locked while busy', async () => {
    const props = composerProps({ modelError: 'Ollama is not reachable.' });
    const user = userEvent.setup();
    const { rerender } = render(<Composer {...props} />);

    expect(screen.getByText(/Models: Ollama is not reachable\./)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Retry connection' }));
    expect(props.onRetryConnection).toHaveBeenCalledTimes(1);
    rerender(<Composer {...props} busy />);
    expect(screen.getByRole('button', { name: 'Retry connection' })).toBeDisabled();
  });

  test.each([
    [0, null],
    [1, '1 document included'],
    [3, '3 documents included'],
  ])('summarises %i included documents', async (count, label) => {
    const props = composerProps({ selectedCount: count });
    render(<Composer {...props} />);
    if (!label) {
      expect(screen.queryByRole('button', { name: /included/ })).not.toBeInTheDocument();
      return;
    }
    await userEvent.setup().click(screen.getByRole('button', { name: label }));
    expect(props.onOpenFiles).toHaveBeenCalledTimes(1);
  });

  test('extra search explains why it is unavailable and reports changes when available', async () => {
    const props = composerProps();
    const user = userEvent.setup();
    const { rerender } = render(<Composer {...props} extraSearchAvailable={false} />);
    const box = screen.getByRole('checkbox', { name: 'Allow extra search' });

    expect(box).toBeDisabled();
    expect(box).toHaveAccessibleDescription('Select a ready, indexed document to allow extra search.');

    rerender(<Composer {...props} />);
    expect(box).not.toHaveAttribute('aria-describedby');
    await user.click(box);
    expect(props.onExtraSearchChange).toHaveBeenCalledWith(true);
  });

  test('offers a Latest button only when the reader has scrolled away from existing messages', async () => {
    const props = composerProps({ follow: false });
    const user = userEvent.setup();
    const { rerender } = render(<Composer {...props} />);

    await user.click(screen.getByRole('button', { name: 'Latest' }));
    expect(props.onFollowLatest).toHaveBeenCalledTimes(1);
    rerender(<Composer {...props} hasMessages={false} />);
    expect(screen.queryByRole('button', { name: 'Latest' })).not.toBeInTheDocument();
    rerender(<Composer {...props} follow />);
    expect(screen.queryByRole('button', { name: 'Latest' })).not.toBeInTheDocument();
  });
});

describe('ContextMeter', () => {
  test('shows the limit alone before usage is known', () => {
    const { container } = render(<ContextMeter meter={{ limit: 32768, percent: 0, label: '' }} />);
    expect(container).toHaveTextContent('Context 32,768 tokens');
    expect(container.querySelector('.context-track span')).toHaveStyle({ width: '0%' });
  });

  test('marks estimated usage and fills the track proportionally', () => {
    const { container } = render(
      <ContextMeter meter={{ limit: 8192, used: 2048, estimated: true, percent: 25, label: '' }} />,
    );
    expect(container).toHaveTextContent('~2,048 / 8,192');
    expect(container.querySelector('.context-track span')).toHaveStyle({ width: '25%' });
  });

  test('reports exact usage without the estimate marker', () => {
    const { container } = render(<ContextMeter meter={{ limit: 8192, used: 512, percent: 6, label: '' }} />);
    expect(container).toHaveTextContent('512 / 8,192');
    expect(container).not.toHaveTextContent('~');
  });
});

describe('ThinkingControl', () => {
  const noop = () => undefined;

  test.each([
    ['no model', undefined, 'Standard response'],
    ['a model without thinking', { ...toggleModel, thinking: { type: 'none' } }, 'Standard response'],
    ['a model that always thinks', { ...toggleModel, thinking: { type: 'always' } }, 'Always thinking'],
    [
      'a levels model without levels',
      { ...toggleModel, thinking: { type: 'levels', levels: [] } },
      'Standard response',
    ],
  ] as const)('shows a static label for %s', (_label, model, text) => {
    render(
      <ThinkingControl model={model as Model | undefined} busy={false} thinkValue={noop} onThinkChange={vi.fn()} />,
    );
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });

  test('a toggle model reports its state and the new choice for that model', async () => {
    const onThinkChange = vi.fn();
    const { rerender } = render(
      <ThinkingControl model={toggleModel} busy={false} thinkValue={() => false} onThinkChange={onThinkChange} />,
    );
    await userEvent.setup().click(screen.getByRole('checkbox', { name: /Thinking Off/ }));
    expect(onThinkChange).toHaveBeenCalledWith(true, 'toggle:1b');

    rerender(<ThinkingControl model={toggleModel} busy thinkValue={() => true} onThinkChange={onThinkChange} />);
    expect(screen.getByRole('checkbox', { name: /Thinking On/ })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: /Thinking On/ })).toBeDisabled();
  });

  test('a levels model offers its levels and reports the chosen level', async () => {
    const graded: Model = { ...toggleModel, id: 'graded', thinking: { type: 'levels', levels: ['low', 'high'] } };
    const onThinkChange = vi.fn();
    render(<ThinkingControl model={graded} busy={false} thinkValue={() => 'low'} onThinkChange={onThinkChange} />);
    const level = screen.getByRole('combobox', { name: 'Thinking level' });

    expect(level).toHaveValue('low');
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['low', 'high']);
    await userEvent.setup().selectOptions(level, 'high');
    expect(onThinkChange).toHaveBeenCalledWith('high', 'graded');
  });
});

describe('ErrorBanner', () => {
  test('renders nothing without a message', () => {
    const { container } = render(<ErrorBanner message="" busy={false} loading={false} onReload={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });

  test('announces the message and offers Reload and Dismiss', async () => {
    const onReload = vi.fn();
    const onDismiss = vi.fn();
    const user = userEvent.setup();
    render(<ErrorBanner message="Disk full." busy={false} loading={false} onReload={onReload} onDismiss={onDismiss} />);

    expect(screen.getByRole('alert')).toHaveTextContent('Disk full.');
    await user.click(screen.getByRole('button', { name: 'Reload' }));
    await user.click(screen.getByRole('button', { name: 'Dismiss error' }));
    expect(onReload).toHaveBeenCalledTimes(1);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  test('cannot be dismissed when no dismiss action is offered and cannot reload while busy or loading', () => {
    const { rerender } = render(<ErrorBanner message="Corrupt settings." busy loading={false} onReload={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Dismiss error' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload' })).toBeDisabled();
    rerender(<ErrorBanner message="Corrupt settings." busy={false} loading onReload={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Reload' })).toBeDisabled();
  });
});

describe('GoalEditor', () => {
  const goalProps = {
    goalDraft: 'Learn graphs',
    goalSavable: true,
    goalSaving: false,
    goalNotice: '',
    busy: false,
    topicReady: true,
    onChange: vi.fn(),
    onSubmit: vi.fn((event: React.FormEvent) => event.preventDefault()),
  };

  test('labels the goal, counts characters and limits its length', () => {
    render(<GoalEditor {...goalProps} />);
    const goal = screen.getByRole('textbox', { name: /Your learning goal for this topic/ });
    expect(goal).toHaveAttribute('maxlength', '2000');
    expect(screen.getByText(/12\/2000/)).toBeInTheDocument();
  });

  test('shows saving progress and an announced notice', () => {
    const { rerender } = render(<GoalEditor {...goalProps} goalSavable={false} goalSaving />);
    expect(screen.getByRole('button', { name: 'Saving…' })).toBeDisabled();
    rerender(<GoalEditor {...goalProps} goalNotice="Learning goal saved for this topic." />);
    expect(screen.getByRole('status')).toHaveTextContent('Learning goal saved for this topic.');
  });

  test('locks the field while busy or before the topic is ready', () => {
    const { rerender } = render(<GoalEditor {...goalProps} busy />);
    expect(screen.getByRole('textbox', { name: /Your learning goal/ })).toBeDisabled();
    rerender(<GoalEditor {...goalProps} topicReady={false} />);
    expect(screen.getByRole('textbox', { name: /Your learning goal/ })).toBeDisabled();
  });
});

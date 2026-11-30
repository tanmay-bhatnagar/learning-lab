import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { App } from '../src/App';
import type { Model } from '../src/api/types';
import { SettingsPage } from '../src/components/SettingsPage';
import { installFakeApi, settle } from './fakeApi';

const qwen: Model = {
  id: 'qwen3.5:9b-q4_K_M',
  name: 'qwen3.5:9b-q4_K_M',
  display_name: 'Qwen 3.5 · 9B',
  thinking: { type: 'toggle' },
};
const llama: Model = { id: 'llama3:8b', name: 'llama3:8b', display_name: 'Llama 3 · 8B', thinking: { type: 'none' } };
const graded: Model = {
  id: 'graded:20b',
  name: 'graded:20b',
  display_name: 'Graded reasoner',
  thinking: { type: 'levels', levels: ['low', 'medium', 'high'] },
};

beforeEach(() => {
  window.localStorage.clear();
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900, writable: true });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function renderReady() {
  const user = userEvent.setup();
  render(<App />);
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());
  return user;
}

async function openSettings(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Settings' }));
  await screen.findByRole('heading', { name: 'Workspace settings' });
}

describe('workspace bootstrap failures', () => {
  test('a failed topic list is shown with its detail and recovers through Reload', async () => {
    const fake = installFakeApi();
    fake.failNext({ method: 'GET', path: '/topics' }, 500, 'Workspace root is unavailable.');
    const user = userEvent.setup();
    render(<App />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Workspace root is unavailable.');
    expect(screen.getByRole('button', { name: 'Create your first topic' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Topic A' })).not.toBeInTheDocument();

    await user.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Reload' }));

    expect(await screen.findByRole('button', { name: 'Topic A' })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('Hello from Topic A')).toBeInTheDocument());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('a failed settings load blocks every settings write until Reload succeeds', async () => {
    const fake = installFakeApi();
    fake.failNext({ method: 'GET', path: '/settings' }, 500, 'Settings file is corrupt.');
    const user = userEvent.setup();
    render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load settings: Settings file is corrupt.');
    expect(screen.queryByRole('button', { name: 'Dismiss error' })).not.toBeInTheDocument();

    await openSettings(user);
    expect(screen.getByRole('combobox', { name: 'Default model' })).toBeDisabled();
    expect(screen.getByRole('spinbutton', { name: /Context limit/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Save settings' })).toBeDisabled();

    await user.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Reload' }));

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(screen.getByRole('combobox', { name: 'Default model' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Save settings' })).toBeEnabled();
    expect(fake.requestsTo({ method: 'PUT', path: '/settings' })).toHaveLength(0);
  });

  test('an unreachable model server leaves chat unavailable and Retry connection recovers it', async () => {
    const fake = installFakeApi();
    fake.failNext({ method: 'GET', path: '/models' }, 503, 'Ollama is not reachable.');
    const user = userEvent.setup();
    render(<App />);

    expect(await screen.findByText(/Models: Ollama is not reachable\./)).toBeInTheDocument();
    const composer = await screen.findByRole('textbox', { name: 'Message' });
    expect(composer).toHaveAttribute('placeholder', 'Choose an available model in settings to start…');
    expect(screen.getByRole('button', { name: 'Choose model in settings' })).toBeInTheDocument();
    await user.type(composer, 'Hello?');
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Retry connection' }));

    await waitFor(() => expect(screen.queryByText(/Models:/)).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Current model: Qwen 3.5 · 9B' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled();
  });
});

describe('settings page', () => {
  test('shows the switching state while a model selection is saved, then uses it for chat', async () => {
    const fake = installFakeApi({ models: [qwen, llama], settings: { context_limit: 8192 } });
    const user = await renderReady();
    await openSettings(user);
    const held = fake.pauseNext({ method: 'PUT', path: '/settings' });

    await user.selectOptions(screen.getByRole('combobox', { name: 'Default model' }), llama.id);
    await held.reached;

    expect(screen.getByRole('status')).toHaveTextContent('Switching to Llama 3 · 8B…');
    expect(screen.getByRole('combobox', { name: 'Default model' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Save settings' })).toBeDisabled();
    held.release();
    expect(await screen.findByText('Llama 3 · 8B selected. Your next message will use it.')).toBeInTheDocument();
    expect(fake.requestsTo({ method: 'PUT', path: '/settings' })[0].body).toMatchObject({
      model: llama.id,
      context_limit: 32768,
    });

    await user.click(screen.getByRole('button', { name: 'Back to workspace' }));
    expect(screen.getByRole('button', { name: 'Current model: Llama 3 · 8B' })).toBeInTheDocument();
    await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Which model?');
    await user.click(screen.getByRole('button', { name: 'Send message' }));
    await screen.findByText('Echo: Which model?');
    expect(
      fake.requestsTo({ method: 'POST', path: '/topics/topic-a/conversations/default/chat' })[0].body,
    ).toMatchObject({ model: llama.id, context_limit: 32768 });
  });

  test('a rejected model selection reports the server detail and keeps the saved model', async () => {
    const fake = installFakeApi({ models: [qwen, llama] });
    const user = await renderReady();
    await openSettings(user);
    fake.failNext({ method: 'PUT', path: '/settings' }, 500, 'Settings could not be written.');

    await user.selectOptions(screen.getByRole('combobox', { name: 'Default model' }), llama.id);

    expect(await screen.findByRole('alert')).toHaveTextContent('Settings could not be written.');
    expect(screen.getByRole('combobox', { name: 'Default model' })).toHaveValue(qwen.id);
    expect(screen.getByRole('combobox', { name: 'Default model' })).toBeEnabled();
    expect(fake.settings.model).toBe(qwen.id);
  });

  test('rejects an out-of-range context limit before contacting the server', async () => {
    const fake = installFakeApi();
    const user = await renderReady();
    await openSettings(user);
    const contextLimit = screen.getByRole('spinbutton', { name: /Context limit/ });

    await user.clear(contextLimit);
    await user.type(contextLimit, '512');
    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    await settle();

    expect(contextLimit).toBeInvalid();
    expect(fake.requestsTo({ method: 'PUT', path: '/settings' })).toHaveLength(0);
    expect(screen.queryByText(/Settings saved/)).not.toBeInTheDocument();

    await user.clear(contextLimit);
    await user.type(contextLimit, '32769');
    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    await settle();
    expect(contextLimit).toBeInvalid();
    expect(fake.requestsTo({ method: 'PUT', path: '/settings' })).toHaveLength(0);

    await user.clear(contextLimit);
    await user.type(contextLimit, '1024');
    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(await screen.findByText(/Settings saved/)).toBeInTheDocument();
    expect(fake.settings.context_limit).toBe(1024);
  });

  test('Back to workspace discards an unsaved draft', async () => {
    installFakeApi();
    const user = await renderReady();
    await openSettings(user);
    const contextLimit = screen.getByRole('spinbutton', { name: /Context limit/ });
    await user.clear(contextLimit);
    await user.type(contextLimit, '4096');

    await user.click(screen.getByRole('button', { name: 'Back to workspace' }));
    expect(screen.getByRole('heading', { name: 'Topic A' })).toBeInTheDocument();
    await openSettings(user);

    expect(screen.getByRole('spinbutton', { name: /Context limit/ })).toHaveValue(32768);
  });

  test('a saved parser becomes the default on the files page and a save failure shows its detail', async () => {
    const fake = installFakeApi();
    const user = await renderReady();
    await openSettings(user);
    fake.failNext({ method: 'PUT', path: '/settings' }, 400, 'Unsupported parser setting.');
    await user.selectOptions(screen.getAllByRole('combobox', { name: 'PDF parser' })[0], 'markitdown');
    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Unsupported parser setting.');
    expect(screen.queryByText(/Settings saved/)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(await screen.findByText('Settings saved. They will apply to your next message.')).toBeInTheDocument();
    expect(fake.settings.parser).toBe('markitdown');
    await user.click(screen.getByRole('button', { name: 'Back to workspace' }));
    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    expect(screen.getByRole('combobox', { name: 'PDF parser' })).toHaveValue('markitdown');
  });

  test('the thinking toggle is remembered per model and sent with chat', async () => {
    const fake = installFakeApi({ models: [qwen] });
    const user = await renderReady();

    await user.click(screen.getByRole('checkbox', { name: /Thinking Off/ }));

    expect(screen.getByRole('checkbox', { name: /Thinking On/ })).toBeChecked();
    await waitFor(() =>
      expect(JSON.parse(window.localStorage.getItem('lab-thinking') ?? '{}')).toEqual({ [qwen.id]: true }),
    );
    await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Think about it');
    await user.click(screen.getByRole('button', { name: 'Send message' }));
    await screen.findByText('Echo: Think about it');
    expect(fake.requestsTo({ method: 'POST', path: /\/chat$/ })[0].body).toMatchObject({ think: true });
  });

  test('a graded reasoning model sends the chosen effort level', async () => {
    const fake = installFakeApi({ models: [graded], settings: { model: graded.id } });
    const user = await renderReady();
    const level = screen.getByRole('combobox', { name: 'Thinking level' });
    expect(level).toHaveValue('low');

    await user.selectOptions(level, 'high');
    await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Think hard');
    await user.click(screen.getByRole('button', { name: 'Send message' }));

    await screen.findByText('Echo: Think hard');
    expect(fake.requestsTo({ method: 'POST', path: /\/chat$/ })[0].body).toMatchObject({ think: 'high' });
  });
});

describe('SettingsPage rendering', () => {
  const settings = {
    model: 'missing:7b',
    context_limit: 32768,
    parser: 'docling',
    embedding_model: 'nomic-embed-text',
    retrieval_top_k: 6,
  };
  const props = {
    draft: settings,
    settings,
    models: [llama],
    busy: false,
    settingsReady: true,
    saving: false,
    switching: '',
    selectionStatus: '',
    selectionError: '',
    modelError: '',
    notice: '',
    thinkValue: () => undefined,
    onDraftChange: vi.fn(),
    onSelectModel: vi.fn(),
    onRefreshModels: vi.fn(),
    onThinkChange: vi.fn(),
    onSave: vi.fn(),
    onBack: vi.fn(),
  };

  test('keeps a saved but unavailable model visible and labelled as unavailable', () => {
    render(<SettingsPage {...props} />);

    const select = screen.getByRole('combobox', { name: 'Default model' });
    expect(select).toHaveValue('missing:7b');
    expect(within(select).getByRole('option', { name: /missing.*7B.*\(unavailable\)/i })).toBeInTheDocument();
    expect(within(select).getByRole('option', { name: 'Select a model' })).toBeDisabled();
  });

  test('describes the draft model and keeps unimplemented providers disabled', () => {
    render(
      <SettingsPage
        {...props}
        draft={{ ...settings, model: llama.id }}
        settings={{ ...settings, model: llama.id }}
        draftModel={{ ...llama, quantization: 'Q4_K_M', size_bytes: 4.7e9 }}
      />,
    );

    expect(screen.getByLabelText(`Technical model id: ${llama.id}`)).toBeInTheDocument();
    expect(screen.getByText(/4-bit · 4\.7 GB download; runtime memory is additional\./)).toBeInTheDocument();
    for (const provider of ['OpenAI', 'Grok', 'Anthropic', 'Gemini']) {
      expect(screen.getByRole('button', { name: new RegExp(`^${provider}`) })).toBeDisabled();
    }
  });

  test('cannot save without a model even when settings are ready', () => {
    render(<SettingsPage {...props} draft={{ ...settings, model: '' }} settings={{ ...settings, model: '' }} />);

    expect(screen.getByRole('button', { name: 'Save settings' })).toBeDisabled();
    expect(screen.getByRole('combobox', { name: 'Default model' })).toHaveValue('');
  });

  test('locks every settings write while settings are not ready, busy or saving, even with a model chosen', () => {
    const ready = { ...props, draft: { ...settings, model: llama.id }, settings: { ...settings, model: llama.id } };
    const { rerender } = render(<SettingsPage {...ready} />);
    expect(screen.getByRole('button', { name: 'Save settings' })).toBeEnabled();

    for (const state of [{ settingsReady: false }, { busy: true }, { saving: true }]) {
      rerender(<SettingsPage {...ready} {...state} />);
      expect(screen.getByRole('button', { name: /Save settings|Saving/ })).toBeDisabled();
    }
    rerender(<SettingsPage {...ready} settingsReady={false} />);
    expect(screen.getByRole('combobox', { name: 'Default model' })).toBeDisabled();
    expect(screen.getByRole('spinbutton', { name: /Context limit/ })).toBeDisabled();
  });

  test('announces selection errors as alerts and model list errors inline', () => {
    render(<SettingsPage {...props} selectionError="Model rejected." modelError="Ollama is not reachable." />);

    expect(screen.getByRole('alert')).toHaveTextContent('Model rejected.');
    expect(screen.getByText('Ollama is not reachable.')).toBeInTheDocument();
  });
});

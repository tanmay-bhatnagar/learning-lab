import { FileText, Map, MessageSquare, ScanSearch, ScrollText } from 'lucide-react';

type Tab = 'chat' | 'files' | 'trace' | 'map' | 'progress';

type Props = {
  tab: Tab;
  fileCount: number;
  onTab: (tab: Tab) => void;
};

export function WorkspaceTabs({ tab, fileCount, onTab }: Props) {
  return (
    <div className="tabs">
      <button aria-pressed={tab === 'chat'} className={tab === 'chat' ? 'active' : ''} onClick={() => onTab('chat')}>
        <MessageSquare size={16} /> Conversation
      </button>
      <button aria-pressed={tab === 'files'} className={tab === 'files' ? 'active' : ''} onClick={() => onTab('files')}>
        <FileText size={16} /> Attached files <span className="count">{fileCount}</span>
      </button>
      <button aria-pressed={tab === 'trace'} className={tab === 'trace' ? 'active' : ''} onClick={() => onTab('trace')}>
        <ScanSearch size={16} /> Retrieval trace
      </button>
      <button aria-pressed={tab === 'map'} className={tab === 'map' ? 'active' : ''} onClick={() => onTab('map')}>
        <Map size={16} /> Map
      </button>
      <button
        aria-pressed={tab === 'progress'}
        className={tab === 'progress' ? 'active' : ''}
        onClick={() => onTab('progress')}
      >
        <ScrollText size={16} /> Topic progress
      </button>
    </div>
  );
}

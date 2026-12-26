import { useId, useState, type KeyboardEvent, type ReactNode } from "react";

type Tab = { id: string; label: string; content: () => ReactNode };

/** Arrow keys move between the tabs, and Tab goes to the content. */
export function Tabs({ label, tabs }: { label: string; tabs: Tab[] }) {
  const id = useId();
  const [chosen, setChosen] = useState(tabs[0]?.id);
  const move = (event: KeyboardEvent<HTMLElement>) => {
    const place = tabs.findIndex((tab) => tab.id === chosen);
    const next = {
      ArrowRight: tabs[(place + 1) % tabs.length],
      ArrowLeft: tabs.at(place - 1),
      Home: tabs[0],
      End: tabs.at(-1),
    }[event.key];
    if (next) {
      event.preventDefault();
      setChosen(next.id);
      document.getElementById(`${id}-${next.id}`)?.focus();
    }
  };
  return (
    <div className="tab-area">
      <div className="tabs" role="tablist" aria-label={label} onKeyDown={move}>
        {tabs.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            className="tab"
            id={`${id}-${tab.id}`}
            aria-selected={tab.id === chosen}
            aria-controls={`${id}-content`}
            tabIndex={tab.id === chosen ? 0 : -1}
            onClick={() => {
              setChosen(tab.id);
            }}
          >
            {tab.label}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id={`${id}-content`}
        className="tab-content"
        aria-labelledby={`${id}-${chosen ?? ""}`}
        tabIndex={0}
      >
        {tabs.find((tab) => tab.id === chosen)?.content()}
      </div>
    </div>
  );
}

/** The composer's @ menu: which query is open, the highlighted option, keyboard control. */
import { useState, type KeyboardEvent, type RefObject } from "react";

import { filterMentionOptions, findMentionQuery, removeMentionQuery, type MentionQuery } from "./mentions";

export interface MentionOption {
  id: string;
  name: string;
}

interface Options {
  text: string;
  setText: (text: string) => void;
  options: readonly MentionOption[];
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  onChoose: (option: MentionOption) => void;
}

export function useMentionMenu({ text, setText, options, textareaRef, onChoose }: Options) {
  const [mention, setMention] = useState<MentionQuery | null>(null);
  const [active, setActive] = useState(0);
  const matches = mention ? filterMentionOptions(options, mention.query) : [];
  const open = mention !== null && matches.length > 0;

  function sync(value: string, caret: number) {
    setMention(findMentionQuery(value, caret));
    setActive(0);
  }

  function focusAt(caret: number) {
    requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(caret, caret);
    });
  }

  function choose(option: MentionOption) {
    if (!mention) return;
    const next = removeMentionQuery(text, mention);
    setText(next.text);
    setMention(null);
    onChoose(option);
    focusAt(next.caret);
  }

  /** Type an @ at the caret (the toolbar button). */
  function openMenu() {
    const el = textareaRef.current;
    if (!el) return;
    const caret = el.selectionStart ?? text.length;
    const needsSpace = caret > 0 && !/\s$/.test(text.slice(0, caret));
    const insert = `${needsSpace ? " " : ""}@`;
    const value = text.slice(0, caret) + insert + text.slice(caret);
    setText(value);
    sync(value, caret + insert.length);
    focusAt(caret + insert.length);
  }

  /** Arrow keys, Enter/Tab and Escape while the menu is open; true when handled. */
  function handleKey(event: KeyboardEvent<HTMLTextAreaElement>): boolean {
    if (!open) return false;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i + step + matches.length) % matches.length);
      return true;
    }
    if (event.key === "Enter" || event.key === "Tab") {
      event.preventDefault();
      const option = matches[active];
      if (option) choose(option);
      return true;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      setMention(null);
      return true;
    }
    return false;
  }

  return {
    mention,
    matches,
    open,
    active,
    setActive,
    sync,
    choose,
    openMenu,
    handleKey,
    close: () => setMention(null),
  };
}

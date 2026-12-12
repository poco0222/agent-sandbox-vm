import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { Check, ChevronDown, Search } from "lucide-react";
import css from "./Picker.module.css";

type Option = { value: string; label: string };
interface PickerProps {
  name: string;
  label: string;
  value: string;
  options: Option[];
  onSelect: (value: string) => void;
  placeholder?: string;
  searchable?: boolean;
  disabled?: boolean;
}

// Keep focus on the combobox. Only committed values belong in FormData.
export default function Picker({name, label, value, options, onSelect, placeholder, searchable, disabled}: PickerProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const [above, setAbove] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const selected = options.findIndex(option => option.value === value);
  const text = options[selected]?.label;
  const term = query.trim().toLowerCase();
  const matches = term ? options.filter(o => o.label.toLowerCase().includes(term)) : options;
  const active = matches[index];
  const expanded = open && !disabled;
  const listId = name + "-options";

  useLayoutEffect(() => {
    if (!expanded) {
      const field = box.current?.querySelector<HTMLInputElement>("input[role=combobox]");
      if (field && field === document.activeElement) field.select();
      return;
    }
    // Start with context on both sides of the current choice in a long list.
    const menu = list.current;
    const current = menu?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (menu && current) menu.scrollTop = current.offsetTop - (menu.clientHeight - current.offsetHeight) / 2;
    const place = () => {
      const rect = box.current!.getBoundingClientRect();
      const below = window.innerHeight - rect.bottom;
      const unit = parseFloat(getComputedStyle(document.documentElement).fontSize);
      setAbove(below < 18 * unit && rect.top - 4 * unit > below);
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place);
    };
  }, [expanded]);

  useLayoutEffect(() => {
    const menu = list.current;
    const row = menu?.children[index] as HTMLElement | undefined;
    if (!menu || !row) return;
    if (row.offsetTop < menu.scrollTop) menu.scrollTop = row.offsetTop;
    else if (row.offsetTop + row.offsetHeight > menu.scrollTop + menu.clientHeight)
      menu.scrollTop = row.offsetTop + row.offsetHeight - menu.clientHeight;
  }, [expanded, index, query]);

  function show() {
    setIndex(Math.max(0, selected));
    setOpen(true);
  }
  function close() {
    setOpen(false);
    setQuery("");
  }
  function commit(option: Option) {
    close();
    if (option.value !== value) onSelect(option.value);
  }
  function keyDown(e: KeyboardEvent) {
    if (e.nativeEvent.isComposing) return;
    switch (e.key) {
      case "ArrowDown":
      case "ArrowUp":
        if (!expanded) show();
        else setIndex(Math.max(0, Math.min(matches.length - 1, index + (e.key === "ArrowDown" ? 1 : -1))));
        break;
      case "Home":
      case "End":
        if (!expanded || query) return;
        setIndex(e.key === "Home" ? 0 : matches.length - 1);
        break;
      case " ":
        if (searchable) return;
        // Space on a button selects the highlighted item just like Enter.
      case "Enter":
        if (!expanded) show();
        else if (active) commit(active);
        break;
      case "Escape":
        if (!expanded) return;
        close();
        break;
      default: return;
    }
    e.preventDefault();
  }
  const control = {
    id: name, role: "combobox", disabled,
    "aria-expanded": expanded, "aria-controls": expanded ? listId : undefined,
    "aria-activedescendant": expanded && active ? listId + "-" + index : undefined,
    "aria-required": Boolean(placeholder), onKeyDown: keyDown, onBlur: close,
    className: css.control, title: text,
  };
  return <div className={css.field}>
    <label htmlFor={name}>{label}</label>
    <div ref={box} className={css.box} data-open={expanded}>
      <input type="hidden" name={name} value={value} disabled={disabled} />
      {searchable ? <input {...control} autoComplete="off" aria-autocomplete="list"
        placeholder={expanded ? "输入关键词筛选" : placeholder}
        value={expanded ? query : text ?? ""}
        onClick={e => { e.currentTarget.focus(); if (!expanded) show(); }}
        onFocus={e => e.currentTarget.select()}
        onChange={e => {
          e.stopPropagation();
          setQuery(e.target.value);
          setIndex(0);
          setOpen(true);
        }} />
        : <button {...control} type="button" onClick={e => {
          e.currentTarget.focus();
          if (expanded) close(); else show();
        }}>{text}</button>}
      {expanded && searchable ? <Search /> : <ChevronDown />}
      {/* A scrollable list can otherwise enter the Tab order just as blur removes it. */}
      {expanded && <ul ref={list} id={listId} role="listbox" aria-label={label} tabIndex={-1}
        className={css.menu} data-above={above} onMouseDown={e => e.preventDefault()}>
        {matches.map((option, i) => <li key={option.value} id={listId + "-" + i} role="option"
          aria-selected={option.value === value} data-active={i === index}
          onPointerMove={e => { if (e.pointerType === "mouse" && i !== index) setIndex(i); }} onClick={() => commit(option)}>
          <span>{option.label}</span>{option.value === value && <Check />}
        </li>)}
        {!matches.length && <li role="option" aria-disabled="true">没有匹配项，请更换关键词</li>}
      </ul>}
    </div>
  </div>;
}

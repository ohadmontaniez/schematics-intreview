import { KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { Supplier } from "./types";

interface SupplierComboboxProps {
  id?: string;
  suppliers: Supplier[];
  value: number | null;
  onChange: (supplierId: number | null) => void;
  onCreateSupplier: (name: string) => Promise<Supplier | null>;
  disabled?: boolean;
}

export default function SupplierCombobox({
  id = "supplier-combobox",
  suppliers,
  value,
  onChange,
  onCreateSupplier,
  disabled = false,
}: SupplierComboboxProps) {
  const selectedSupplier = useMemo(
    () => suppliers.find((s) => s.id === value) ?? null,
    [suppliers, value],
  );

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(selectedSupplier?.name ?? "");
  const [isFiltering, setIsFiltering] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [creating, setCreating] = useState(false);

  const containerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setQuery(selectedSupplier?.name ?? "");
    setIsFiltering(false);
  }, [selectedSupplier]);

  useEffect(() => {
    if (!open) return;
    const handleOutsideClick = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
        setIsFiltering(false);
        setQuery(selectedSupplier?.name ?? "");
      }
    };
    document.addEventListener("mousedown", handleOutsideClick);
    return () => document.removeEventListener("mousedown", handleOutsideClick);
  }, [open, selectedSupplier]);

  const trimmedQuery = query.trim();

  const filteredSuppliers = useMemo(() => {
    if (!isFiltering || !trimmedQuery) return suppliers;
    const needle = trimmedQuery.toLowerCase();
    return suppliers.filter((s) => s.name.toLowerCase().includes(needle));
  }, [suppliers, isFiltering, trimmedQuery]);

  const hasExactMatch = useMemo(() => {
    if (!trimmedQuery) return false;
    const needle = trimmedQuery.toLowerCase();
    return suppliers.some((s) => s.name.toLowerCase() === needle);
  }, [suppliers, trimmedQuery]);

  const showCreateOption = isFiltering && trimmedQuery.length > 0 && !hasExactMatch;
  const totalOptions = filteredSuppliers.length + (showCreateOption ? 1 : 0);

  useEffect(() => {
    setActiveIndex(0);
  }, [query, open]);

  const closeAndReset = () => {
    setOpen(false);
    setIsFiltering(false);
    setQuery(selectedSupplier?.name ?? "");
  };

  const handleSelect = (supplier: Supplier) => {
    onChange(supplier.id);
    setQuery(supplier.name);
    setIsFiltering(false);
    setOpen(false);
  };

  const handleClear = () => {
    onChange(null);
    setQuery("");
    setIsFiltering(false);
    setOpen(true);
    inputRef.current?.focus();
  };

  const handleCreate = async () => {
    if (!trimmedQuery || creating || disabled) return;
    setCreating(true);
    try {
      const created = await onCreateSupplier(trimmedQuery);
      if (created) {
        onChange(created.id);
        setQuery(created.name);
        setIsFiltering(false);
        setOpen(false);
      }
    } finally {
      setCreating(false);
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (disabled || creating) return;

    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      if (totalOptions > 0) {
        setActiveIndex((prev) => (prev + 1) % totalOptions);
      }
      return;
    }

    if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      if (totalOptions > 0) {
        setActiveIndex((prev) => (prev - 1 + totalOptions) % totalOptions);
      }
      return;
    }

    if (e.key === "Enter" && open) {
      e.preventDefault();
      if (activeIndex < filteredSuppliers.length) {
        handleSelect(filteredSuppliers[activeIndex]);
      } else if (showCreateOption) {
        void handleCreate();
      }
      return;
    }

    if (e.key === "Escape" && open) {
      e.preventDefault();
      closeAndReset();
    }
  };

  return (
    <div
      className="supplier-combobox"
      ref={containerRef}
      onBlur={(e) => {
        if (creating) return;
        if (!containerRef.current?.contains(e.relatedTarget as Node | null)) {
          closeAndReset();
        }
      }}
    >
      <div className={`combobox-control${open ? " is-open" : ""}`}>
        <input
          ref={inputRef}
          id={id}
          type="text"
          className="combobox-input"
          value={query}
          placeholder="Select or add a supplier..."
          autoComplete="off"
          role="combobox"
          aria-expanded={open}
          aria-autocomplete="list"
          aria-controls={`${id}-listbox`}
          disabled={disabled}
          readOnly={creating}
          onFocus={() => setOpen(true)}
          onClick={() => setOpen(true)}
          onChange={(e) => {
            setQuery(e.target.value);
            setIsFiltering(true);
            if (!open) setOpen(true);
          }}
          onKeyDown={handleKeyDown}
        />
        {(value !== null || query.length > 0) && !disabled && !creating && (
          <button
            type="button"
            tabIndex={-1}
            className="combobox-icon-btn combobox-clear"
            aria-label="Clear supplier"
            onMouseDown={(e) => e.preventDefault()}
            onClick={handleClear}
          >
            &times;
          </button>
        )}
        <button
          type="button"
          tabIndex={-1}
          className={`combobox-icon-btn combobox-chevron${open ? " is-open" : ""}`}
          aria-label={open ? "Close supplier list" : "Open supplier list"}
          disabled={disabled || creating}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            if (open) {
              closeAndReset();
            } else {
              setIsFiltering(false);
              setOpen(true);
              inputRef.current?.focus();
            }
          }}
        >
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path
              d="M4 6l4 4 4-4"
              stroke="currentColor"
              strokeWidth="1.75"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      </div>

      {open && (
        <div id={`${id}-listbox`} className="combobox-menu" role="listbox">
          <div className="combobox-options">
            {filteredSuppliers.length === 0 ? (
              <div className="combobox-empty">
                {suppliers.length === 0 ? "No suppliers yet" : "No matching suppliers"}
              </div>
            ) : (
              filteredSuppliers.map((supplier, idx) => {
                const isSelected = supplier.id === value;
                const isActive = idx === activeIndex;
                return (
                  <button
                    key={supplier.id}
                    type="button"
                    tabIndex={-1}
                    role="option"
                    aria-selected={isSelected}
                    className={`combobox-option${isActive ? " is-active" : ""}${
                      isSelected ? " is-selected" : ""
                    }`}
                    onMouseDown={(e) => e.preventDefault()}
                    onMouseEnter={() => setActiveIndex(idx)}
                    onClick={() => handleSelect(supplier)}
                  >
                    <span className="combobox-option-name">{supplier.name}</span>
                    {isSelected && (
                      <svg
                        className="combobox-check"
                        width="14"
                        height="14"
                        viewBox="0 0 16 16"
                        fill="none"
                        aria-hidden="true"
                      >
                        <path
                          d="M3.5 8.5l3 3 6-6.5"
                          stroke="currentColor"
                          strokeWidth="1.8"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        />
                      </svg>
                    )}
                  </button>
                );
              })
            )}
          </div>

          {showCreateOption && (
            <div className="combobox-footer">
              <button
                type="button"
                tabIndex={-1}
                role="option"
                aria-selected={false}
                disabled={creating}
                className={`combobox-add-btn${
                  activeIndex === filteredSuppliers.length ? " is-active" : ""
                }`}
                onMouseDown={(e) => e.preventDefault()}
                onMouseEnter={() => setActiveIndex(filteredSuppliers.length)}
                onClick={() => void handleCreate()}
              >
                <span className="combobox-plus-badge" aria-hidden="true">
                  <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
                    <path
                      d="M8 3v10M3 8h10"
                      stroke="currentColor"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                    />
                  </svg>
                </span>
                <span>
                  {creating ? (
                    <>Adding &ldquo;{trimmedQuery}&rdquo;&hellip;</>
                  ) : (
                    <>
                      Add <strong className="combobox-add-name">{trimmedQuery}</strong>
                    </>
                  )}
                </span>
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

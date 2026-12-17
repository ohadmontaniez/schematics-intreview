import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import SupplierCombobox from "./SupplierCombobox";
import {
  AdminProduct,
  Category,
  EmergencyStatus,
  ProductWriteDto,
  Supplier,
  formatCents,
} from "./types";

interface FormState {
  name: string;
  description: string;
  category: Category;
  priceDollars: string;
  photo_url: string;
  is_published: boolean;
  costDollars: string;
  supplier_id: number | null;
  private_note: string;
}

const DEFAULT_EMERGENCY_MESSAGE =
  "The system is currently running in emergency mode and there is no database connection. " +
  "Your change cannot be saved right now — you may cancel this change and keep serving " +
  "the cached storefront, or stop the shop (Site is Offline).";

const EMPTY_EMERGENCY_STATUS: EmergencyStatus = {
  site_offline: false,
};

const EMPTY_FORM: FormState = {
  name: "",
  description: "",
  category: "beans",
  priceDollars: "18.00",
  photo_url: "",
  is_published: false,
  costDollars: "8.00",
  supplier_id: null,
  private_note: "",
};

function toFormState(product: AdminProduct): FormState {
  return {
    name: product.name,
    description: product.description,
    category: product.category,
    priceDollars: (product.price_cents / 100).toFixed(2),
    photo_url: product.photo_url,
    is_published: product.is_published,
    costDollars: (product.cost_cents / 100).toFixed(2),
    supplier_id: product.supplier_id,
    private_note: product.private_note,
  };
}

interface ValidationErrorItem {
  loc?: (string | number)[];
  msg?: string;
}

interface ParsedApiError {
  dbUnavailableMessage: string | null;
  message: string;
}

function formatValidationDetail(items: ValidationErrorItem[]): string {
  const messages = items
    .map((item) => {
      const msg = typeof item.msg === "string" ? item.msg.replace(/^Value error,\s*/i, "") : "";
      if (!msg) return "";
      const path = Array.isArray(item.loc)
        ? item.loc.filter((part) => part !== "body" && part !== "query" && part !== "path")
        : [];
      return path.length > 0 ? `${path.join(".")}: ${msg}` : msg;
    })
    .filter(Boolean);
  return messages.join("; ");
}

async function parseApiError(res: Response, fallback: string): Promise<ParsedApiError> {
  try {
    const data = (await res.json()) as { code?: string; detail?: unknown };
    if (res.status === 503 && data.code === "DB_UNAVAILABLE") {
      const msg = typeof data.detail === "string" ? data.detail : DEFAULT_EMERGENCY_MESSAGE;
      return { dbUnavailableMessage: msg, message: msg };
    }
    if (Array.isArray(data.detail)) {
      const formatted = formatValidationDetail(data.detail as ValidationErrorItem[]);
      return { dbUnavailableMessage: null, message: formatted || fallback };
    }
    if (typeof data.detail === "string" && data.detail.trim()) {
      return { dbUnavailableMessage: null, message: data.detail };
    }
  } catch {
    return { dbUnavailableMessage: null, message: fallback };
  }
  return { dbUnavailableMessage: null, message: fallback };
}

export default function Admin() {
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  const [products, setProducts] = useState<AdminProduct[]>([]);
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [emergencyStatus, setEmergencyStatus] = useState<EmergencyStatus>(EMPTY_EMERGENCY_STATUS);
  const [cachedView, setCachedView] = useState(false);
  const [emergencyPrompt, setEmergencyPrompt] = useState<string | null>(null);
  const [emergencyBusy, setEmergencyBusy] = useState(false);

  const [email, setEmail] = useState("admin@cornerroast.com");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);

  const [searchQuery, setSearchQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<"all" | Category>("all");
  const [statusFilter, setStatusFilter] = useState<"all" | "published" | "unpublished">("all");

  const resetAuthSession = useCallback(() => {
    setAuthenticated(false);
    setProducts([]);
    setSuppliers([]);
    setEmergencyStatus(EMPTY_EMERGENCY_STATUS);
    setCachedView(false);
    setFormOpen(false);
    setEditingId(null);
    setEmergencyPrompt(null);
  }, []);

  const loadProducts = useCallback(async () => {
    setError(null);
    try {
      const [productsRes, suppliersRes, statusRes] = await Promise.all([
        fetch("/api/admin/products", { credentials: "same-origin" }),
        fetch("/api/admin/suppliers", { credentials: "same-origin" }),
        fetch("/api/admin/emergency/status", { credentials: "same-origin" }),
      ]);
      if (productsRes.status === 401 || suppliersRes.status === 401 || statusRes.status === 401) {
        resetAuthSession();
        return;
      }
      if (!productsRes.ok || !suppliersRes.ok) {
        setError("Failed to load admin catalog");
        setAuthenticated((prev) => (prev === null ? false : prev));
        return;
      }
      const [productsData, suppliersData] = (await Promise.all([
        productsRes.json(),
        suppliersRes.json(),
      ])) as [AdminProduct[], Supplier[]];
      setProducts(productsData);
      setSuppliers(suppliersData);
      setCachedView(productsRes.headers.get("X-Emergency-Cached") === "1");
      if (statusRes.ok) {
        setEmergencyStatus((await statusRes.json()) as EmergencyStatus);
      }
      setAuthenticated(true);
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? `Unable to reach the server (${err.message})`
          : "Unable to reach the server",
      );
      setAuthenticated((prev) => (prev === null ? false : prev));
    }
  }, [resetAuthSession]);

  useEffect(() => {
    void loadProducts();
  }, [loadProducts]);

  const handleLogin = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const res = await fetch("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ email, password }),
      });
      if (!res.ok) {
        const parsed = await parseApiError(res, "Invalid email or password");
        setError(parsed.message);
        return;
      }
      setPassword("");
      await loadProducts();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Unable to reach the server");
    }
  };

  const handleLogout = async () => {
    try {
      await fetch("/api/admin/logout", { method: "POST", credentials: "same-origin" });
    } catch {
      // Clear local admin UI state even if the network request fails.
    }
    resetAuthSession();
  };

  const handleCreateSupplier = async (name: string): Promise<Supplier | null> => {
    setError(null);
    try {
      const res = await fetch("/api/admin/suppliers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ name }),
      });
      if (res.status === 401) {
        resetAuthSession();
        return null;
      }
      if (!res.ok) {
        const parsed = await parseApiError(res, "Failed to add supplier");
        if (parsed.dbUnavailableMessage !== null) {
          setEmergencyPrompt(parsed.dbUnavailableMessage);
          return null;
        }
        throw new Error(parsed.message);
      }
      const created = (await res.json()) as Supplier;
      setSuppliers((prev) => {
        const next = prev.some((s) => s.id === created.id) ? prev : [...prev, created];
        return [...next].sort((a, b) =>
          a.name.localeCompare(b.name, undefined, { sensitivity: "base" }),
        );
      });
      return created;
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to add supplier");
      return null;
    }
  };

  const openAddForm = () => {
    setEditingId(null);
    setForm(EMPTY_FORM);
    setFormOpen(true);
    setError(null);
    setNotice(null);
  };

  const openEditForm = (product: AdminProduct) => {
    setEditingId(product.id);
    setForm(toFormState(product));
    setFormOpen(true);
    setError(null);
    setNotice(null);
  };

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setNotice(null);

    const parsedPrice = Number(form.priceDollars);
    const parsedCost = Number(form.costDollars);
    if (
      form.priceDollars.trim() === "" ||
      form.costDollars.trim() === "" ||
      !Number.isFinite(parsedPrice) ||
      !Number.isFinite(parsedCost)
    ) {
      setError("Price and cost must be valid numbers");
      setSaving(false);
      return;
    }

    const payload: ProductWriteDto = {
      name: form.name.trim(),
      description: form.description.trim(),
      category: form.category,
      price_cents: Math.round(parsedPrice * 100),
      photo_url: form.photo_url.trim(),
      is_published: form.is_published,
      cost_cents: Math.round(parsedCost * 100),
      supplier_id: form.supplier_id,
      private_note: form.private_note.trim(),
    };

    try {
      const url = editingId === null ? "/api/admin/products" : `/api/admin/products/${editingId}`;
      const method = editingId === null ? "POST" : "PUT";
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify(payload),
      });
      if (res.status === 401) {
        resetAuthSession();
        return;
      }
      if (!res.ok) {
        const parsed = await parseApiError(res, "Failed to save product");
        if (parsed.dbUnavailableMessage !== null) {
          setEmergencyPrompt(parsed.dbUnavailableMessage);
          return;
        }
        throw new Error(parsed.message);
      }
      setFormOpen(false);
      await loadProducts();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to save product");
    } finally {
      setSaving(false);
    }
  };

  const handleTogglePublish = async (id: number) => {
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`/api/admin/products/${id}/publish`, {
        method: "PATCH",
        credentials: "same-origin",
      });
      if (res.status === 401) {
        resetAuthSession();
        return;
      }
      if (!res.ok) {
        const parsed = await parseApiError(res, "Failed to toggle publish status");
        if (parsed.dbUnavailableMessage !== null) {
          setEmergencyPrompt(parsed.dbUnavailableMessage);
          return;
        }
        setError(parsed.message);
        return;
      }
      const updated = (await res.json()) as AdminProduct;
      setProducts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to toggle publish status");
    }
  };

  const handleDelete = async (product: AdminProduct) => {
    if (!window.confirm(`Delete "${product.name}"?`)) return;
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`/api/admin/products/${product.id}`, {
        method: "DELETE",
        credentials: "same-origin",
      });
      if (res.status === 401) {
        resetAuthSession();
        return;
      }
      if (!res.ok) {
        const parsed = await parseApiError(res, "Failed to delete product");
        if (parsed.dbUnavailableMessage !== null) {
          setEmergencyPrompt(parsed.dbUnavailableMessage);
          return;
        }
        setError(parsed.message);
        return;
      }
      setProducts((prev) => prev.filter((p) => p.id !== product.id));
      if (editingId === product.id) {
        setFormOpen(false);
        setEditingId(null);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to delete product");
    }
  };

  const handleTerminateSystem = async () => {
    setEmergencyBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/admin/emergency/terminate", {
        method: "POST",
        credentials: "same-origin",
      });
      if (res.status === 401) {
        resetAuthSession();
        return;
      }
      if (!res.ok) {
        setError("Failed to stop the shop");
        return;
      }
      setEmergencyStatus((await res.json()) as EmergencyStatus);
      setEmergencyPrompt(null);
      setFormOpen(false);
      setNotice("Shop stopped. Shoppers are now shown the Site is Offline page.");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to stop the shop");
    } finally {
      setEmergencyBusy(false);
    }
  };

  const handleRestoreSystem = async () => {
    setEmergencyBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/admin/emergency/restore", {
        method: "POST",
        credentials: "same-origin",
      });
      if (res.status === 401) {
        resetAuthSession();
        return;
      }
      if (!res.ok) {
        setError("Failed to bring the shop back online");
        return;
      }
      setEmergencyStatus((await res.json()) as EmergencyStatus);
      setNotice("Storefront is back online.");
      await loadProducts();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to bring the shop back online");
    } finally {
      setEmergencyBusy(false);
    }
  };

  const filteredProducts = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return products.filter((product) => {
      if (categoryFilter !== "all" && product.category !== categoryFilter) return false;
      if (statusFilter === "published" && !product.is_published) return false;
      if (statusFilter === "unpublished" && product.is_published) return false;
      if (!q) return true;
      return (
        product.name.toLowerCase().includes(q) ||
        product.description.toLowerCase().includes(q) ||
        (product.supplier?.name.toLowerCase().includes(q) ?? false) ||
        product.private_note.toLowerCase().includes(q) ||
        String(product.id).includes(q)
      );
    });
  }, [products, searchQuery, categoryFilter, statusFilter]);

  const hasActiveFilters =
    searchQuery.trim() !== "" || categoryFilter !== "all" || statusFilter !== "all";

  if (authenticated === null) {
    return <p className="muted">Checking session...</p>;
  }

  if (!authenticated) {
    return (
      <section className="login-box">
        <h1>Manager Login</h1>
        {error && <p className="error-banner">{error}</p>}
        <form onSubmit={(e) => void handleLogin(e)} className="stack-form">
          <label>
            Email
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          <button type="submit" className="btn btn-primary">
            Sign In
          </button>
        </form>
      </section>
    );
  }

  const publishedCount = products.filter((p) => p.is_published).length;
  const showEmergencyBanner = emergencyStatus.site_offline || cachedView;

  return (
    <section>
      <div className="section-header">
        <div>
          <h1>Product Catalog (Admin)</h1>
          <p className="muted">
            {products.length} total ({publishedCount} published, {products.length - publishedCount}{" "}
            unpublished)
          </p>
        </div>
        <div className="filter-bar">
          <button type="button" className="btn btn-primary" onClick={openAddForm}>
            + Add Product
          </button>
          <button type="button" className="btn" onClick={() => void handleLogout()}>
            Log Out
          </button>
        </div>
      </div>

      {showEmergencyBanner && (
        <div className="emergency-banner" role="alert">
          <div>
            <strong>Emergency Mode</strong>
            <p className="emergency-banner-text">
              {emergencyStatus.site_offline
                ? "The shop is currently stopped and showing shoppers the Site is Offline page."
                : "Database connection is currently unavailable; viewing cached catalog."}
            </p>
          </div>
          {emergencyStatus.site_offline && (
            <div className="emergency-banner-actions">
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={emergencyBusy}
                onClick={() => void handleRestoreSystem()}
              >
                Bring Shop Back Online
              </button>
            </div>
          )}
        </div>
      )}

      {notice && (
        <div className="notice-banner" role="status" aria-live="polite">
          <span>{notice}</span>
          <button
            type="button"
            className="notice-dismiss"
            aria-label="Dismiss notice"
            onClick={() => setNotice(null)}
          >
            &times;
          </button>
        </div>
      )}
      {error && <p className="error-banner">{error}</p>}

      {formOpen && (
        <div className="panel">
          <div className="modal-header">
            <h2>{editingId === null ? "Add Product" : `Edit Product #${editingId}`}</h2>
            <button type="button" className="btn" onClick={() => setFormOpen(false)}>
              Cancel
            </button>
          </div>
          <form onSubmit={(e) => void handleSave(e)} className="admin-form">
            <label>
              Name
              <input
                type="text"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                required
              />
            </label>
            <label>
              Category
              <select
                value={form.category}
                onChange={(e) => setForm({ ...form, category: e.target.value as Category })}
              >
                <option value="beans">beans</option>
                <option value="gear">gear</option>
                <option value="gifts">gifts</option>
              </select>
            </label>
            <label>
              Price (USD)
              <input
                type="number"
                step="0.01"
                min="0"
                value={form.priceDollars}
                onChange={(e) => setForm({ ...form, priceDollars: e.target.value })}
                required
              />
            </label>
            <label>
              Cost (USD, internal)
              <input
                type="number"
                step="0.01"
                min="0"
                value={form.costDollars}
                onChange={(e) => setForm({ ...form, costDollars: e.target.value })}
                required
              />
            </label>
            <div className="field-group">
              <label htmlFor="admin-supplier-combobox">Supplier (internal)</label>
              <SupplierCombobox
                id="admin-supplier-combobox"
                suppliers={suppliers}
                value={form.supplier_id}
                onChange={(supplier_id) => setForm((prev) => ({ ...prev, supplier_id }))}
                onCreateSupplier={handleCreateSupplier}
                disabled={saving}
              />
            </div>
            <label>
              Photo URL
              <input
                type="url"
                value={form.photo_url}
                onChange={(e) => setForm({ ...form, photo_url: e.target.value })}
                required
              />
            </label>
            <label className="full-width">
              Description
              <textarea
                rows={3}
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                required
              />
            </label>
            <label className="full-width">
              Private Note (internal)
              <textarea
                rows={2}
                value={form.private_note}
                onChange={(e) => setForm({ ...form, private_note: e.target.value })}
              />
            </label>
            <label className="checkbox-row full-width">
              <input
                type="checkbox"
                checked={form.is_published}
                onChange={(e) => setForm({ ...form, is_published: e.target.checked })}
              />
              Published on storefront
            </label>
            <div className="full-width">
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? "Saving..." : "Save Product"}
              </button>
            </div>
          </form>
        </div>
      )}

      <div className="admin-toolbar" role="search" aria-label="Filter admin products">
        <input
          type="search"
          className="admin-search-input"
          placeholder="Search by name, supplier, note, or ID..."
          aria-label="Search products"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
        />
        <select
          aria-label="Filter by category"
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value as "all" | Category)}
        >
          <option value="all">All categories</option>
          <option value="beans">beans</option>
          <option value="gear">gear</option>
          <option value="gifts">gifts</option>
        </select>
        <select
          aria-label="Filter by publish status"
          value={statusFilter}
          onChange={(e) =>
            setStatusFilter(e.target.value as "all" | "published" | "unpublished")
          }
        >
          <option value="all">All statuses</option>
          <option value="published">Published</option>
          <option value="unpublished">Unpublished</option>
        </select>
        {hasActiveFilters && (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setSearchQuery("");
              setCategoryFilter("all");
              setStatusFilter("all");
            }}
          >
            Clear
          </button>
        )}
        <span className="admin-toolbar-count muted">
          Showing {filteredProducts.length} of {products.length}
        </span>
      </div>

      <div className="table-wrap">
        <table className="admin-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>Name</th>
              <th>Category</th>
              <th>Price</th>
              <th>Cost</th>
              <th>Supplier</th>
              <th>Status</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {filteredProducts.length === 0 ? (
              <tr>
                <td colSpan={8} className="muted">
                  No products match the current search or filters.
                </td>
              </tr>
            ) : (
              filteredProducts.map((product) => (
                <tr key={product.id}>
                  <td>{product.id}</td>
                  <td>
                    <strong>{product.name}</strong>
                    {product.private_note && (
                      <div className="note-preview">{product.private_note}</div>
                    )}
                  </td>
                  <td>{product.category}</td>
                  <td>{formatCents(product.price_cents)}</td>
                  <td>{formatCents(product.cost_cents)}</td>
                  <td>{product.supplier?.name || "—"}</td>
                  <td>
                    <span
                      className={
                        product.is_published ? "badge badge-published" : "badge badge-draft"
                      }
                    >
                      {product.is_published ? "Published" : "Unpublished"}
                    </span>
                  </td>
                  <td className="actions-cell">
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => void handleTogglePublish(product.id)}
                    >
                      {product.is_published ? "Unpublish" : "Publish"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => openEditForm(product)}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      onClick={() => void handleDelete(product)}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {emergencyPrompt && (
        <div className="modal-backdrop" onClick={() => !emergencyBusy && setEmergencyPrompt(null)}>
          <div
            className="modal emergency-modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-labelledby="emergency-modal-title"
          >
            <div className="modal-header">
              <h2 id="emergency-modal-title">Emergency Mode — No Database Connection</h2>
            </div>
            <p className="emergency-modal-body">{emergencyPrompt}</p>
            <div className="modal-actions">
              <button
                type="button"
                className="btn"
                disabled={emergencyBusy}
                onClick={() => setEmergencyPrompt(null)}
              >
                Cancel (Keep Shop Running)
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={emergencyBusy}
                onClick={() => void handleTerminateSystem()}
              >
                Stop Shop (Site Offline)
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

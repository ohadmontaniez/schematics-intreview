import { useCallback, useEffect, useRef, useState } from "react";
import { Category, PublicProduct, formatCents } from "./types";

type FilterValue = "all" | Category;

const FILTERS: { label: string; value: FilterValue }[] = [
  { label: "All", value: "all" },
  { label: "Beans", value: "beans" },
  { label: "Gear", value: "gear" },
  { label: "Gifts", value: "gifts" },
];

const UNAVAILABLE_NOTICE = "This product is no longer available.";

function buildProductsUrl(targetCategory: FilterValue, version: number | null): string {
  const params = new URLSearchParams();
  if (targetCategory !== "all") params.set("category", targetCategory);
  if (version !== null) params.set("v", String(version));
  const query = params.toString();
  return query ? `/api/products?${query}` : "/api/products";
}

function buildProductDetailUrl(id: number, version: number | null): string {
  return version !== null ? `/api/products/${id}?v=${version}` : `/api/products/${id}`;
}

function parseVersionHeader(res: Response): number | null {
  const raw = res.headers.get("X-Catalog-Version");
  if (raw === null) return null;
  const parsed = Number.parseInt(raw, 10);
  return Number.isNaN(parsed) ? null : parsed;
}

async function isSiteOfflineResponse(res: Response): Promise<boolean> {
  if (res.status !== 503) return false;
  try {
    const data = (await res.json()) as { code?: string };
    return data.code === "SITE_OFFLINE";
  } catch {
    return false;
  }
}

export default function Storefront() {
  const [category, setCategory] = useState<FilterValue>("all");
  const [products, setProducts] = useState<PublicProduct[]>([]);
  const [loading, setLoading] = useState(true);
  const [siteOffline, setSiteOffline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<PublicProduct | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const mountedRef = useRef(true);
  const categoryRef = useRef<FilterValue>(category);
  const selectedRef = useRef<PublicProduct | null>(selected);
  const siteOfflineRef = useRef<boolean>(siteOffline);
  const catalogVersionRef = useRef<number | null>(null);
  const fetchSeqRef = useRef(0);
  const detailSeqRef = useRef(0);

  categoryRef.current = category;
  selectedRef.current = selected;
  siteOfflineRef.current = siteOffline;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadProducts = useCallback(
    async (targetCategory: FilterValue, version: number | null, silent: boolean) => {
      const seq = ++fetchSeqRef.current;
      if (!silent) {
        setLoading(true);
        setError(null);
      }

      try {
        const res = await fetch(buildProductsUrl(targetCategory, version));
        if (await isSiteOfflineResponse(res)) {
          if (!mountedRef.current || seq !== fetchSeqRef.current) return;
          setSiteOffline(true);
          setSelected(null);
          setDetailLoading(false);
          setError(null);
          return;
        }
        if (!res.ok) throw new Error("Failed to load products");
        const responseVersion = parseVersionHeader(res);
        const data = (await res.json()) as PublicProduct[];

        if (!mountedRef.current || seq !== fetchSeqRef.current) return;
        const resolvedVersion = responseVersion ?? version;
        if (resolvedVersion !== null) {
          const latestSeen = catalogVersionRef.current;
          if (latestSeen !== null && resolvedVersion < latestSeen) {
            void loadProducts(targetCategory, latestSeen, true);
            return;
          }
          catalogVersionRef.current = resolvedVersion;
        }
        setSiteOffline(false);
        setProducts(data);
        setError(null);

        const openItem = selectedRef.current;
        if (silent && openItem !== null) {
          const updatedInList = data.find((item) => item.id === openItem.id);
          if (updatedInList) {
            setSelected(updatedInList);
          } else if (targetCategory === "all") {
            setSelected(null);
            setNotice(UNAVAILABLE_NOTICE);
          } else {
            const detailRes = await fetch(buildProductDetailUrl(openItem.id, resolvedVersion));
            if (!mountedRef.current || selectedRef.current?.id !== openItem.id) return;
            if (await isSiteOfflineResponse(detailRes)) {
              setSiteOffline(true);
              setSelected(null);
              return;
            }
            if (detailRes.status === 404) {
              setSelected(null);
              setNotice(UNAVAILABLE_NOTICE);
            } else if (detailRes.ok) {
              const freshDetail = (await detailRes.json()) as PublicProduct;
              if (mountedRef.current && selectedRef.current?.id === openItem.id) {
                setSelected(freshDetail);
              }
            }
          }
        }
      } catch (err: unknown) {
        if (!mountedRef.current || seq !== fetchSeqRef.current) return;
        if (!silent) {
          setError(err instanceof Error ? err.message : "Failed to load products");
        }
      } finally {
        if (mountedRef.current && seq === fetchSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [],
  );

  useEffect(() => {
    void loadProducts(category, catalogVersionRef.current, false);
  }, [category, loadProducts]);

  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource("/api/products/events");

    const onCatalogEvent = (event: Event) => {
      const message = event as MessageEvent<string>;
      let incomingVersion: number | null = null;
      try {
        const parsed = JSON.parse(message.data) as { version?: unknown };
        if (typeof parsed.version === "number") {
          incomingVersion = parsed.version;
        }
      } catch {
        return;
      }
      if (incomingVersion === null) return;
      if (catalogVersionRef.current === null && !siteOfflineRef.current) {
        // Initial mount loadProducts() is already in flight; record version to skip duplicate fetch.
        catalogVersionRef.current = incomingVersion;
        return;
      }
      if (incomingVersion === catalogVersionRef.current && !siteOfflineRef.current) return;

      catalogVersionRef.current = incomingVersion;
      void loadProducts(categoryRef.current, incomingVersion, true);
    };

    const onStatusEvent = (event: Event) => {
      const message = event as MessageEvent<string>;
      try {
        const parsed = JSON.parse(message.data) as { offline?: unknown };
        if (parsed.offline === true) {
          setSiteOffline(true);
          setSelected(null);
          setDetailLoading(false);
          setError(null);
        } else if (parsed.offline === false) {
          setSiteOffline(false);
          void loadProducts(categoryRef.current, catalogVersionRef.current, false);
        }
      } catch {
        return;
      }
    };

    source.addEventListener("catalog", onCatalogEvent);
    source.addEventListener("status", onStatusEvent);
    return () => {
      source.removeEventListener("catalog", onCatalogEvent);
      source.removeEventListener("status", onStatusEvent);
      source.close();
    };
  }, [loadProducts]);

  useEffect(() => {
    if (!selected) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        detailSeqRef.current += 1;
        setSelected(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selected]);

  const closeDetail = () => {
    detailSeqRef.current += 1;
    setSelected(null);
    setDetailLoading(false);
  };

  const openDetail = async (id: number) => {
    const seq = ++detailSeqRef.current;
    setNotice(null);
    setDetailLoading(true);
    try {
      const res = await fetch(buildProductDetailUrl(id, catalogVersionRef.current));
      if (!mountedRef.current || seq !== detailSeqRef.current) return;
      if (await isSiteOfflineResponse(res)) {
        setSiteOffline(true);
        setSelected(null);
        return;
      }
      if (res.status === 404) {
        setSelected(null);
        setNotice(UNAVAILABLE_NOTICE);
        void loadProducts(categoryRef.current, catalogVersionRef.current, true);
        return;
      }
      if (!res.ok) throw new Error("Product unavailable");
      const data = (await res.json()) as PublicProduct;
      if (mountedRef.current && seq === detailSeqRef.current) {
        setSelected(data);
      }
    } catch (err: unknown) {
      if (mountedRef.current && seq === detailSeqRef.current) {
        setError(err instanceof Error ? err.message : "Failed to load product");
      }
    } finally {
      if (mountedRef.current && seq === detailSeqRef.current) {
        setDetailLoading(false);
      }
    }
  };

  if (siteOffline) {
    return (
      <section className="offline-screen" role="status" aria-live="polite">
        <span className="badge badge-offline">Site Offline</span>
        <h1>Corner Roast Is Temporarily Offline</h1>
        <p className="muted">
          Our storefront is currently paused for emergency maintenance. Please check back shortly.
        </p>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void loadProducts(category, catalogVersionRef.current, false)}
        >
          Check Again
        </button>
      </section>
    );
  }

  return (
    <section>
      <div className="section-header">
        <div>
          <h1>Freshly Roasted Coffee &amp; Gear</h1>
          <p className="muted">Showing {products.length} published products</p>
        </div>
        <div className="filter-bar" role="group" aria-label="Category filter">
          {FILTERS.map((f) => (
            <button
              key={f.value}
              type="button"
              className={category === f.value ? "btn btn-primary" : "btn"}
              onClick={() => setCategory(f.value)}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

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
      {loading ? (
        <p className="muted">Loading products...</p>
      ) : products.length === 0 ? (
        <p className="muted">No products found in this category.</p>
      ) : (
        <div className="product-grid">
          {products.map((product) => (
            <button
              key={product.id}
              type="button"
              className="product-card"
              onClick={() => void openDetail(product.id)}
            >
              <img
                src={product.photo_url}
                alt={product.name}
                className="product-photo"
                loading="lazy"
              />
              <div className="product-card-body">
                <span className="category-tag">{product.category}</span>
                <h2 className="product-title">{product.name}</h2>
                <p className="product-price">{formatCents(product.price_cents)}</p>
              </div>
            </button>
          ))}
        </div>
      )}

      {(selected || detailLoading) && (
        <div className="modal-backdrop" onClick={closeDetail}>
          <div
            className="modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
          >
            {detailLoading || !selected ? (
              <p className="muted">Loading product details...</p>
            ) : (
              <>
                <div className="modal-header">
                  <span className="category-tag">{selected.category}</span>
                  <button type="button" className="btn" onClick={closeDetail}>
                    Close
                  </button>
                </div>
                <img src={selected.photo_url} alt={selected.name} className="modal-photo" />
                <h2>{selected.name}</h2>
                <p className="modal-price">{formatCents(selected.price_cents)}</p>
                <p className="modal-description">{selected.description}</p>
              </>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

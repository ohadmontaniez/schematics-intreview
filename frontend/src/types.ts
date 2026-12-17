export type Category = "beans" | "gear" | "gifts";

export interface Supplier {
  id: number;
  name: string;
}

export interface PublicProduct {
  id: number;
  name: string;
  description: string;
  category: Category;
  price_cents: number;
  photo_url: string;
  updated_at: string;
}

export interface AdminProduct extends PublicProduct {
  is_published: boolean;
  cost_cents: number;
  supplier_id: number | null;
  supplier: Supplier | null;
  private_note: string;
}

export interface ProductWriteDto {
  name: string;
  description: string;
  category: Category;
  price_cents: number;
  photo_url: string;
  is_published: boolean;
  cost_cents: number;
  supplier_id: number | null;
  private_note: string;
}

export interface EmergencyStatus {
  site_offline: boolean;
}

export function formatCents(cents: number): string {
  return `$${(cents / 100).toFixed(2)}`;
}

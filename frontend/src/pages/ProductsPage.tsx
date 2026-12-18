import React, { useEffect, useState } from "react";
import { Edit3, Plus, Search, Trash2, X } from "lucide-react";
import { apiRequest } from "../api/client";
import type { Product } from "../types";

const EMPTY_FORM = {
  sku: "",
  name: "",
  brand: "SDZ Bakery",
  model: "500g Bakery Cake Box (100% Eggless)",
  category: "Cakes & Pastries",
  price_inr: 450,
  discount_percent: 10,
  discount_label: "Bakery Approved Price",
  stock_quantity: 40,
  description: "",
  warranty: "Best within 48 hours refrigerated",
  specs_json: "{}",
};

export const ProductsPage: React.FC = () => {
  const [products, setProducts] = useState<Product[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [category, setCategory] = useState("all");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Product | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [error, setError] = useState<string | null>(null);

  const loadProducts = async () => {
    const q = new URLSearchParams();
    if (category !== "all") q.set("category", category);
    if (search.trim()) q.set("search", search.trim());
    const data = await apiRequest<{
      products: Product[];
      categories: string[];
    }>(`/api/admin/products?${q.toString()}`);
    setProducts(data.products);
    setCategories(data.categories);
  };

  useEffect(() => {
    loadProducts().catch(() => {});
  }, [category]);

  const openCreate = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
    setError(null);
    setModalOpen(true);
  };

  const openEdit = (p: Product) => {
    setEditing(p);
    setForm({
      sku: p.sku,
      name: p.name,
      brand: p.brand,
      model: p.model,
      category: p.category,
      price_inr: p.mrp_inr,
      discount_percent: p.discount_percent,
      discount_label: p.discount_label,
      stock_quantity: p.stock_quantity,
      description: p.description,
      warranty: p.warranty,
      specs_json: JSON.stringify(p.specifications || {}, null, 2),
    });
    setError(null);
    setModalOpen(true);
  };

  const saveProduct = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    let specs: Record<string, string> = {};
    try {
      specs = JSON.parse(form.specs_json || "{}");
    } catch {
      setError("Details / Specifications must be valid JSON.");
      return;
    }

    try {
      if (editing) {
        await apiRequest(`/api/admin/products/${editing.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            name: form.name,
            brand: form.brand,
            model: form.model,
            category: form.category,
            price_inr: Number(form.price_inr),
            discount_percent: Number(form.discount_percent),
            discount_label: form.discount_label,
            stock_quantity: Number(form.stock_quantity),
            description: form.description,
            warranty: form.warranty,
            specifications: specs,
          }),
        });
      } else {
        await apiRequest("/api/admin/products", {
          method: "POST",
          body: JSON.stringify({
            sku: form.sku,
            name: form.name,
            brand: form.brand,
            model: form.model,
            category: form.category,
            price_inr: Number(form.price_inr),
            discount_percent: Number(form.discount_percent),
            discount_label: form.discount_label,
            stock_quantity: Number(form.stock_quantity),
            description: form.description,
            warranty: form.warranty,
            specifications: specs,
          }),
        });
      }
      setModalOpen(false);
      await loadProducts();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save product");
    }
  };

  const deleteProduct = async (id: number) => {
    if (!window.confirm("Archive this item from SDZ Foods Products' approved catalogue?")) return;
    await apiRequest(`/api/admin/products/${id}`, { method: "DELETE" });
    await loadProducts();
  };

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16, flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Approved Bakery Product Catalogue ({products.length})</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Editable bakery cakes, cookies, breads, rusks, puffs & bulk packs used by AI on incoming & outgoing calls (custom requests outside catalogue are also automatically noted)
          </p>
        </div>

        <div style={{ display: "flex", gap: 8 }}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              loadProducts().catch(() => {});
            }}
            style={{ display: "flex", gap: 8 }}
          >
            <input
              className="input"
              placeholder="Search truffle cake, cookies, bread, rusk..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ width: 250 }}
            />
            <button className="btn" type="submit">
              <Search size={15} />
            </button>
          </form>
          <button className="btn btn-primary" onClick={openCreate}>
            <Plus size={15} /> Add Bakery Item
          </button>
        </div>
      </div>

      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 16 }}>
        {["all", ...categories].map((cat) => (
          <button
            key={cat}
            className={`btn btn-sm ${category === cat ? "btn-primary" : ""}`}
            onClick={() => setCategory(cat)}
          >
            {cat === "all" ? "All Categories" : cat}
          </button>
        ))}
      </div>

      <div className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Product & Packaging</th>
                <th>Category</th>
                <th>Approved Price / MRP</th>
                <th>Stock</th>
                <th>Shelf Life</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {products.map((p) => (
                <tr key={p.id}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{p.name}</div>
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      <code>{p.sku}</code> · {p.model}
                      {p.is_demo_data && (
                        <span className="badge badge-muted" style={{ marginLeft: 6, padding: "1px 6px" }}>
                          Demo
                        </span>
                      )}
                    </div>
                  </td>
                  <td>{p.category}</td>
                  <td className="tabular">
                    <div style={{ fontWeight: 700, color: "var(--brand-teal)" }}>
                      {p.selling_price_formatted}
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      MRP {p.mrp_formatted} {p.discount_label ? `· ${p.discount_label}` : ""}
                    </div>
                  </td>
                  <td>
                    <span className={p.in_stock ? "badge badge-success" : "badge badge-danger"}>
                      {p.in_stock ? `${p.stock_quantity} packs` : "Out of stock"}
                    </span>
                  </td>
                  <td style={{ fontSize: 12.5, maxWidth: 160 }}>{p.warranty}</td>
                  <td>
                    <div style={{ display: "flex", gap: 6 }}>
                      <button className="btn btn-sm" onClick={() => openEdit(p)}>
                        <Edit3 size={13} /> Edit
                      </button>
                      <button className="btn btn-sm" onClick={() => deleteProduct(p.id)}>
                        <Trash2 size={13} color="#b91c1c" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {modalOpen && (
        <div className="modal-backdrop">
          <div className="modal-card card-pad">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
              <h3 style={{ margin: 0 }}>{editing ? `Edit ${editing.name}` : "Add New Bakery Product"}</h3>
              <button className="btn btn-sm" onClick={() => setModalOpen(false)}>
                <X size={15} />
              </button>
            </div>

            <form onSubmit={saveProduct} style={{ display: "grid", gap: 12 }}>
              <div className="split-grid">
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>SKU Code</label>
                  <input
                    className="input"
                    value={form.sku}
                    disabled={!!editing}
                    placeholder="SDZ-CAK-009"
                    onChange={(e) => setForm({ ...form, sku: e.target.value })}
                    required
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Category</label>
                  <input
                    className="input"
                    value={form.category}
                    onChange={(e) => setForm({ ...form, category: e.target.value })}
                    required
                  />
                </div>
              </div>

              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Product Name</label>
                <input
                  className="input"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  required
                />
              </div>

              <div className="split-grid">
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Brand</label>
                  <input
                    className="input"
                    value={form.brand}
                    onChange={(e) => setForm({ ...form, brand: e.target.value })}
                    required
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Pack Size & Packaging</label>
                  <input
                    className="input"
                    value={form.model}
                    onChange={(e) => setForm({ ...form, model: e.target.value })}
                    required
                  />
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>MRP (INR)</label>
                  <input
                    className="input"
                    type="number"
                    value={form.price_inr}
                    onChange={(e) => setForm({ ...form, price_inr: Number(e.target.value) })}
                    required
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Discount %</label>
                  <input
                    className="input"
                    type="number"
                    step="0.01"
                    value={form.discount_percent}
                    onChange={(e) => setForm({ ...form, discount_percent: Number(e.target.value) })}
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Stock Packs</label>
                  <input
                    className="input"
                    type="number"
                    value={form.stock_quantity}
                    onChange={(e) => setForm({ ...form, stock_quantity: Number(e.target.value) })}
                    required
                  />
                </div>
              </div>

              <div className="split-grid">
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Price Label / Offer</label>
                  <input
                    className="input"
                    value={form.discount_label}
                    onChange={(e) => setForm({ ...form, discount_label: e.target.value })}
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Shelf Life (Best Before)</label>
                  <input
                    className="input"
                    value={form.warranty}
                    onChange={(e) => setForm({ ...form, warranty: e.target.value })}
                  />
                </div>
              </div>

              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Verified Description & Benefits</label>
                <textarea
                  className="textarea"
                  rows={2}
                  value={form.description}
                  onChange={(e) => setForm({ ...form, description: e.target.value })}
                />
              </div>

              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Packaging & Verified Details (JSON)</label>
                <textarea
                  className="textarea"
                  rows={3}
                  value={form.specs_json}
                  onChange={(e) => setForm({ ...form, specs_json: e.target.value })}
                />
              </div>

              {error && <div className="badge badge-danger">{error}</div>}

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button type="button" className="btn" onClick={() => setModalOpen(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary">
                  Save Changes
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

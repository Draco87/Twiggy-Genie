import { useState } from "react";
import { api } from "./api.js";

export function Bill({ pricing }) {
  return (
    <dl className="bill">
      <div><dt>Items</dt><dd>₹{pricing.items_total}</dd></div>
      <div><dt>Delivery</dt><dd>₹{pricing.delivery_fee}</dd></div>
      <div><dt>Tax</dt><dd>₹{pricing.tax}</dd></div>
      <div className="total"><dt>Total</dt><dd>₹{pricing.total}</dd></div>
    </dl>
  );
}

export default function Cart({ cart, setCart, onReview }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const setQuantity = async (dish_id, quantity) => {
    setBusy(true);
    setError("");
    try {
      setCart(await api("POST", "/cart/items", { dish_id, quantity, set_quantity: true }));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const empty = !cart?.items.length;
  return (
    <aside className="cart" aria-label="Your cart">
      <h2>Your cart</h2>
      {empty ? (
        <p className="small">Nothing here yet. Ask Genie for something, or browse by cuisine.</p>
      ) : (
        <>
          <p className="from">{cart.restaurant.name} · about {cart.eta_minutes} min</p>
          <ul>
            {cart.items.map((i) => (
              <li key={i.dish_id}>
                <span className="dish">{i.name}</span>
                <span className="qty">
                  <button aria-label={`One less ${i.name}`} disabled={busy} onClick={() => setQuantity(i.dish_id, i.quantity - 1)}>−</button>
                  <b>{i.quantity}</b>
                  <button aria-label={`One more ${i.name}`} disabled={busy} onClick={() => setQuantity(i.dish_id, i.quantity + 1)}>+</button>
                </span>
                <span className="num">₹{i.line_total}</span>
              </li>
            ))}
          </ul>
          {cart.warnings.map((w) => <p key={w} className="error">{w}</p>)}
          <Bill pricing={cart.pricing} />
          <button className="btn" onClick={onReview}>Review with Genie</button>
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </aside>
  );
}

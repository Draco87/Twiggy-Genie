import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";

const time = (hhmm) => {
  const [h, m] = hhmm.split(":").map(Number);
  return `${h % 12 || 12}${m ? `:${String(m).padStart(2, "0")}` : ""} ${h < 12 ? "AM" : "PM"}`;
};

function Menu({ restaurant, onAdd, busy }) {
  const [menu, setMenu] = useState(null);
  const [error, setError] = useState("");
  const load = (e) => {
    if (!e.currentTarget.open || menu) return;
    setError("");
    api("GET", `/restaurants/${restaurant.restaurant_id}/menu`).then(setMenu).catch((err) => setError(err.message));
  };
  const open = restaurant.is_open_now;
  return (
    <details className="place" onToggle={load}>
      <summary>
        <b>{restaurant.name}</b>
        <span className="small">
          ★ {restaurant.rating} · {open ? `from ${restaurant.fastest_eta_minutes} min` : restaurant.accepting_orders ? `closed, opens ${time(restaurant.open_hours.split("-")[0])}` : "not taking orders"}
        </span>
      </summary>
      {error && <p className="error" role="alert">{error}</p>}
      {!menu && !error && <p className="small">Loading the menu…</p>}
      {menu && (
        <ul>
          {menu.dishes.map((d) => (
            <li key={d.dish_id}>
              <span>{d.name}<span className="small"> · {d.veg_type === "nonveg" ? "non-veg" : d.veg_type} · spice {d.spice_level}/5</span></span>
              <span className="num">₹{d.price}</span>
              <button className="add" aria-label={`Add ${d.name}, ₹${d.price}`} disabled={busy || !open} onClick={() => onAdd(d)}>Add</button>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

/** Pick a cuisine, then a restaurant, then a dish. The server only sends dishes this user can eat. */
export default function Browse({ first, cart, setCart, onClose, onReview }) {
  const dialog = useRef(null);
  const [list, setList] = useState(null);
  const [cuisine, setCuisine] = useState(first);
  const [found, setFound] = useState(null);
  const [error, setError] = useState("");
  const [added, setAdded] = useState("");
  const [swap, setSwap] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    dialog.current.showModal();
    api("GET", "/cuisines")
      .then((r) => { setList(r); setCuisine((c) => c || r.cuisines[0]?.cuisine || null); })
      .catch((e) => setError(e.message));
  }, []);
  useEffect(() => {
    if (!cuisine) return undefined;
    let current = true; // ignore a slow answer for a cuisine the user has left
    setFound(null);
    setError("");
    api("GET", `/restaurants?include_closed=true&limit=20&cuisine=${encodeURIComponent(cuisine)}`)
      .then((r) => current && setFound(r.results.sort((a, b) => b.is_open_now - a.is_open_now || b.accepting_orders - a.accepting_orders)))
      .catch((e) => current && setError(e.message));
    return () => { current = false; };
  }, [cuisine]);

  const add = async (dish, replace_cart = false) => {
    setBusy(true);
    setError("");
    setSwap(null);
    setAdded("");
    try {
      setCart(await api("POST", "/cart/items", { dish_id: dish.dish_id, quantity: 1, replace_cart }));
      setAdded(`Added ${dish.name}`);
    } catch (e) {
      if (e.code === "CART_HAS_OTHER_RESTAURANT") setSwap(dish);
      else setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const count = cart?.items.reduce((n, i) => n + i.quantity, 0) || 0;
  const group = list?.cuisines.find((c) => c.cuisine === cuisine);

  return (
    <dialog ref={dialog} className="card browse" onClose={onClose} aria-label="Browse by cuisine">
      <header>
        <div>
          <h2>Browse food{list ? ` in ${list.city}` : ""}</h2>
          <p className="small">Only dishes that fit your diet and allergies.</p>
        </div>
        <button className="link" onClick={() => dialog.current.close()}>Close</button>
      </header>
      <div className="chips" role="group" aria-label="Cuisine">
        {list?.cuisines.map((c) => (
          <button key={c.cuisine} className="pick" aria-pressed={c.cuisine === cuisine} onClick={() => setCuisine(c.cuisine)}>{c.cuisine}</button>
        ))}
      </div>
      <div className="places">
        {group && group.accepting_orders === 0 && (
          <p className="small">
            {group.restaurants === 1 ? `The only ${cuisine} place in ${list.city} isn't` : `None of the ${cuisine} places in ${list.city} are`} taking
            orders right now. You can look at the menu, but not order.
          </p>
        )}
        {group && group.opens_at && <p className="small">All {cuisine} places are closed now. The first opens at {time(group.opens_at)}.</p>}
        {!found && !error && <p className="small">Loading…</p>}
        {list && list.cuisines.length === 0 && <p>Nothing in {list.city} fits your diet and allergies.</p>}
        {found?.map((r) => <Menu key={r.restaurant_id} restaurant={r} onAdd={add} busy={busy} />)}
      </div>
      <footer>
        {error && <p className="error" role="alert">{error}</p>}
        {swap && (
          <div className="swap" role="alert">
            <p>Your cart has food from {cart.restaurant?.name}. Empty it and add {swap.name}?</p>
            <button className="link" onClick={() => setSwap(null)}>Keep my cart</button>
            <button className="btn" onClick={() => add(swap, true)}>Empty and add</button>
          </div>
        )}
        <div className="row end">
          <span className="small" role="status">{added}</span>
          {count > 0 && <button className="btn accent" onClick={onReview}>Review {count} item{count > 1 ? "s" : ""} · ₹{cart.pricing.total}</button>}
        </div>
      </footer>
    </dialog>
  );
}

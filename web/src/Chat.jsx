import { useEffect, useReducer, useRef, useState } from "react";
import { api, chat } from "./api.js";
import { Bill } from "./Cart.jsx";

const IDEAS = [
  "Something spicy under ₹300 in 30 minutes",
  "A light dinner without dairy",
  "Kuch meetha chahiye, ₹200 ke andar",
];
const TOOL_LABELS = {
  search_restaurants: "Searching restaurants", get_menu: "Reading the menu", add_to_cart: "Updating the cart",
  view_cart: "Checking the cart", preview_order: "Pricing the order", place_order: "Placing the order",
  track_order: "Checking the order", cancel_order: "Cancelling the order",
};
const CHANGES_CART = ["add_to_cart", "place_order"];

/** Live events and a reloaded conversation go through the same reducer. */
function reduce(items, e) {
  const last = items[items.length - 1];
  switch (e.type) {
    case "reset": return e.events.reduce(reduce, []);
    case "text":
      if (last?.type === "text") return [...items.slice(0, -1), { ...last, text: last.text + e.text }];
      return [...items, e];
    case "text_reset": return last?.type === "text" ? items.slice(0, -1) : items;
    case "tool_start": return [...items, { type: "tool", id: e.id, name: e.name, input: e.input }];
    case "tool_end": return items.map((i) => (i.type === "tool" && i.id === e.id ? { ...i, ...e, type: "tool", done: true } : i));
    case "user": case "preview": case "order": case "error": return [...items, e];
    default: return items;
  }
}

function Tool({ item }) {
  const input = Object.entries(item.input || {});
  return (
    <details className={`tool ${item.done ? (item.ok ? "ok" : "bad") : "live"}`}>
      <summary><b>{TOOL_LABELS[item.name] || item.name}</b> <span>{item.done ? item.summary : "…"}</span></summary>
      <code>
        {item.name}({input.map(([k, v]) => `${k}: ${JSON.stringify(v)}`).join(", ")})
        {item.code ? ` → ${item.code}` : ""}
      </code>
    </details>
  );
}

const sameItems = (a, b) => JSON.stringify(a.map((i) => [i.dish_id, i.quantity])) === JSON.stringify(b.map((i) => [i.dish_id, i.quantity]));

function Ticket({ preview, active, changed, askAgain, onSay }) {
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const ms = new Date(preview.expires_at) - Date.now();
    const timer = setTimeout(() => setExpired(true), Math.max(0, ms));
    return () => clearTimeout(timer);
  }, [preview.expires_at]);
  return (
    <section className="ticket" aria-label="Order preview">
      <header><h3>{preview.restaurant.name}</h3><span>about {preview.eta_minutes} min</span></header>
      <ul>
        {preview.items.map((i) => (
          <li key={i.dish_id}><span>{i.quantity} × {i.name}</span><span className="num">₹{i.line_total}</span></li>
        ))}
      </ul>
      <Bill pricing={preview.pricing} />
      <p className="small">To {preview.deliver_to}</p>
      {preview.over_budget && <p className="error">This is over your ₹{preview.budget} budget.</p>}
      {active && !expired && !changed && (
        <button className="btn accent" onClick={() => onSay(askAgain ? "Yes, I approve this amount" : "Yes, place the order")}>
          {askAgain ? `Approve ₹${preview.pricing.total}` : "Yes, place the order"}
        </button>
      )}
      {active && (expired || changed) && (
        <button className="btn" onClick={() => onSay("Show me the preview again")}>
          {changed ? "Your cart changed. Update this" : "This expired. Update it"}
        </button>
      )}
    </section>
  );
}

const STEPS = [["PLACED", "Placed"], ["ACCEPTED", "Accepted"], ["PREPARING", "Cooking"], ["OUT_FOR_DELIVERY", "On the way"], ["DELIVERED", "Delivered"]];

function OrderCard({ order: first }) {
  const [order, setOrder] = useState(first);
  const [error, setError] = useState("");
  const finished = ["DELIVERED", "CANCELLED"].includes(order.status);
  useEffect(() => {
    if (finished) return undefined;
    const check = () => api("GET", `/orders/${order.order_id}`).then(setOrder).catch(() => {});
    check();
    const timer = setInterval(check, 15000);
    return () => clearInterval(timer);
  }, [order.order_id, finished]);
  const cancel = () => api("POST", `/orders/${order.order_id}/cancel`).then(setOrder).catch((e) => setError(e.message));
  const at = STEPS.findIndex(([s]) => s === order.status);
  const eta = new Date(order.estimated_delivery_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return (
    <section className="order" aria-label="Order status" aria-live="polite">
      <header>
        <h3>{order.status === "CANCELLED" ? "Order cancelled" : order.status === "DELIVERED" ? "Delivered" : `Arriving around ${eta}`}</h3>
        <span className="num">₹{order.pricing.total}</span>
      </header>
      {order.status !== "CANCELLED" && (
        <ol>{STEPS.map(([s, label], i) => <li key={s} className={i <= at ? "past" : ""} aria-current={i === at ? "step" : undefined}>{label}</li>)}</ol>
      )}
      {order.can_cancel && <button className="link" onClick={cancel}>Cancel order</button>}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

export default function Chat({ cart, onCartChange, ask, place, onBrowse }) {
  const [items, dispatch] = useReducer(reduce, []);
  const [conversation, setConversation] = useState(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(true);
  const [provider, setProvider] = useState(null);
  const end = useRef(null);
  const box = useRef(null);
  const [cuisines, setCuisines] = useState([]);
  useEffect(() => { api("GET", "/cuisines").then((r) => setCuisines(r.cuisines)).catch(() => {}); }, [place]);

  useEffect(() => {
    api("GET", "/chat/latest")
      .then((r) => { setProvider(r.provider); setConversation(r.conversation_id); dispatch({ type: "reset", events: r.events }); })
      .catch((e) => dispatch({ type: "error", message: e.message }))
      .finally(() => setBusy(false));
  }, []);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [items, busy]);

  const say = async (message) => {
    const text = message.trim();
    if (!text || busy) return;
    setDraft("");
    setBusy(true);
    dispatch({ type: "user", text });
    try {
      await chat(text, conversation, (e) => {
        if (e.type === "conversation") setConversation(e.id);
        if (e.type === "tool_end" && CHANGES_CART.includes(e.name)) onCartChange();
        dispatch(e);
      });
    } catch (e) {
      dispatch({ type: "error", message: e.message });
      if (e.code !== "CUT_OFF") setDraft(text); // not delivered, so give the words back
    } finally {
      setBusy(false);
      box.current?.focus();
    }
  };
  const asked = useRef(ask);
  useEffect(() => {
    if (busy || !ask || asked.current === ask) return;
    asked.current = ask;
    say(ask.text);
  }, [ask, busy]);
  const startOver = () => { setConversation(null); dispatch({ type: "reset", events: [] }); };

  // Only the newest preview can be confirmed, and only as the next message.
  const lastUser = items.findLastIndex((i) => i.type === "user");
  const lastPreview = items.findLastIndex((i) => i.type === "preview");
  const highValue = items.findLastIndex((i) => i.code === "HIGH_VALUE_CONFIRMATION_REQUIRED");
  const askAgain = highValue > lastUser && highValue > lastPreview;
  const lastOrder = items.findLastIndex((i) => i.type === "order");
  const orders = new Map(items.map((i, n) => [i.type === "order" ? i.order.order_id : null, n]));
  const last = items[items.length - 1];
  const thinking = busy && last && last.type !== "text" && !(last.type === "tool" && !last.done);

  return (
    <main className="chat">
      <div className="log">
        {items.length === 0 && !busy && (
          <div className="welcome">
            <h2>What do you feel like eating?</h2>
            {IDEAS.map((t) => <button key={t} className="idea" onClick={() => say(t)}>{t}</button>)}
            {cuisines.length > 0 && (
              <>
                <h3>Or browse by cuisine</h3>
                <div className="chips">
                  {cuisines.map((c) => <button key={c.cuisine} className="pick" onClick={() => onBrowse(c.cuisine)}>{c.cuisine}</button>)}
                </div>
              </>
            )}
          </div>
        )}
        {items.map((i, n) => {
          if (i.type === "user") return <p key={n} className="me">{i.text}</p>;
          if (i.type === "text") return <p key={n} className="genie">{i.text}</p>;
          if (i.type === "tool") return <Tool key={n} item={i} />;
          if (i.type === "error") return <p key={n} className="error" role="alert">{i.message}</p>;
          if (i.type === "order") return orders.get(i.order.order_id) === n ? <OrderCard key={`${i.order.order_id}-${n}`} order={i.order} /> : null;
          const active = !busy && n === lastPreview && lastOrder < n && (lastUser < n || askAgain);
          return <Ticket key={n} preview={i.preview} active={active} changed={!sameItems(i.preview.items, cart.items)} askAgain={askAgain} onSay={say} />;
        })}
        {thinking && <p className="thinking" role="status">Genie is thinking…</p>}
        <div ref={end} />
      </div>
      <form className="say" onSubmit={(e) => { e.preventDefault(); say(draft); }}>
        {items.length > 0 && <button type="button" className="link" disabled={busy} onClick={startOver}>New chat</button>}
        <input ref={box} aria-label="Message Genie" placeholder="Tell Genie what you want" maxLength={2000}
          value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus />
        <button className="btn" disabled={busy || !draft.trim()}>Send</button>
        {provider === "gemini" && (
          <p className="small notice">
            Genie runs on Google Gemini's free tier. Google may use your messages, diet, allergies, city, budget and
            orders to improve its products. Your name, email and address are not sent, so please don't type them here.
          </p>
        )}
      </form>
    </main>
  );
}

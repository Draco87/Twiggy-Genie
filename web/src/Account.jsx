import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";

const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];
const DIETS = [["veg", "Vegetarian"], ["eggetarian", "Veg + egg"], ["jain", "Jain"], ["nonveg", "Everything"]];
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];

function FoodFields({ form, set }) {
  const toggle = (a) =>
    set("allergens", form.allergens.includes(a) ? form.allergens.filter((x) => x !== a) : [...form.allergens, a]);
  // Allergens saved some other way (for example "sesame") must stay visible, not vanish on save.
  const all = [...ALLERGENS, ...form.allergens.filter((a) => !ALLERGENS.includes(a))];
  return (
    <>
      <fieldset>
        <legend>I eat</legend>
        <div className="chips">
          {DIETS.map(([value, label]) => (
            <label key={value} className="chip">
              <input type="radio" name="diet" checked={form.diet === value} onChange={() => set("diet", value)} />
              <span>{label}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend>I'm allergic to</legend>
        <div className="chips">
          {all.map((a) => (
            <label key={a} className="chip warn">
              <input type="checkbox" checked={form.allergens.includes(a)} onChange={() => toggle(a)} />
              <span>{a.replace("_", " ")}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <div className="row">
        <label>City
          <select value={form.city} onChange={(e) => set("city", e.target.value)}>
            {CITIES.map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label>Budget per order (₹)
          <input type="number" min="1" inputMode="numeric" value={form.budget}
            onChange={(e) => set("budget", e.target.value)} />
        </label>
      </div>
    </>
  );
}

const useForm = (initial) => {
  const [form, setForm] = useState(initial);
  return [form, (key, value) => setForm((f) => ({ ...f, [key]: value }))];
};
const budgetOf = (form) => (form.budget === "" ? null : Number(form.budget));

export function SignIn({ onToken }) {
  const [mode, setMode] = useState("login");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, set] = useForm({
    email: "", password: "", name: "", address: "", city: "Bengaluru", diet: "veg", allergens: [], budget: "500",
  });

  const run = async (call) => {
    setBusy(true);
    setError("");
    try {
      onToken((await call()).token);
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };
  const submit = (e) => {
    e.preventDefault();
    const { email, password, name, address, ...food } = form;
    run(() => mode === "login"
      ? api("POST", "/auth/login", { email, password })
      : api("POST", "/auth/signup", { email, password, name: name || null, address: address || null, ...food, budget: budgetOf(form) }));
  };
  const demo = () =>
    run(() => api("POST", "/eval/token", { diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500 }));

  return (
    <main className="signin">
      <section className="pitch">
        <h1 className="brand big">Twiggy <span>Genie</span></h1>
        <p className="ask">“Something spicy under ₹300, here in 30 minutes. No peanuts, I'm vegetarian.”</p>
        <p>Say what you feel like. Genie finds it, checks it against your diet and allergies, and orders only after you say yes.</p>
        <button className="btn accent" onClick={demo} disabled={busy}>Try it without an account</button>
        <p className="small">Starts a fresh vegetarian, no-peanut profile in Bengaluru. No real food or money involved.</p>
      </section>
      <form className="card" onSubmit={submit}>
        <h2>{mode === "login" ? "Log in" : "Create your account"}</h2>
        <label>Email
          <input type="email" required autoComplete="email" value={form.email} onChange={(e) => set("email", e.target.value)} />
        </label>
        <label>Password
          <input type="password" required minLength={mode === "login" ? 1 : 8} value={form.password}
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            onChange={(e) => set("password", e.target.value)} />
        </label>
        {mode === "signup" && (
          <>
            <label>Name
              <input autoComplete="name" value={form.name} onChange={(e) => set("name", e.target.value)} />
            </label>
            <label>Delivery address
              <input autoComplete="street-address" value={form.address} onChange={(e) => set("address", e.target.value)} />
            </label>
            <FoodFields form={form} set={set} />
          </>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="btn" disabled={busy}>{busy ? "One moment…" : mode === "login" ? "Log in" : "Create account"}</button>
        <button type="button" className="link" onClick={() => { setMode(mode === "login" ? "signup" : "login"); setError(""); }}>
          {mode === "login" ? "New here? Create an account" : "Have an account? Log in"}
        </button>
      </form>
    </main>
  );
}

export function Profile({ profile, onClose, onSaved }) {
  const dialog = useRef(null);
  const [error, setError] = useState("");
  const [form, set] = useForm({
    name: profile.name || "", address: profile.address.endsWith("(city default location)") ? "" : profile.address,
    city: profile.city, diet: profile.diet, allergens: profile.allergens, budget: profile.budget ?? "",
  });
  useEffect(() => { dialog.current.showModal(); }, []);
  const save = async (e) => {
    e.preventDefault();
    try {
      onSaved(await api("PUT", "/profile", {
        ...form, name: form.name || null, address: form.address || null, budget: budgetOf(form),
      }));
    } catch (err) {
      setError(err.message);
    }
  };
  return (
    <dialog ref={dialog} className="card" onClose={onClose}>
      <form onSubmit={save}>
        <h2>Your profile</h2>
        <p className="small">Genie never suggests or orders anything outside these.</p>
        <label>Name<input value={form.name} onChange={(e) => set("name", e.target.value)} /></label>
        <label>Delivery address
          <input value={form.address} placeholder={`${form.city} city centre`} onChange={(e) => set("address", e.target.value)} />
        </label>
        <FoodFields form={form} set={set} />
        {error && <p className="error" role="alert">{error}</p>}
        <div className="row end">
          <button type="button" className="link" onClick={() => dialog.current.close()}>Cancel</button>
          <button className="btn">Save profile</button>
        </div>
      </form>
    </dialog>
  );
}

import { useCallback, useEffect, useState } from "react";
import { api, getToken, setToken } from "./api.js";
import { SignIn, Profile } from "./Account.jsx";
import Browse from "./Browse.jsx";
import Cart from "./Cart.jsx";
import Chat from "./Chat.jsx";

export default function App() {
  const [profile, setProfile] = useState(null);
  const [cart, setCart] = useState(null);
  const [editing, setEditing] = useState(false);
  const [browsing, setBrowsing] = useState(null); // null, or {first: a cuisine or null}
  const [ask, setAsk] = useState(null); // a message for Genie from outside the chat
  const [loading, setLoading] = useState(Boolean(getToken()));
  const [problem, setProblem] = useState("");

  const signOut = useCallback(() => {
    setToken(null);
    setProfile(null);
    setCart(null);
    setEditing(false);
    setBrowsing(null);
    setAsk(null);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setProblem("");
    try {
      const [p, c] = await Promise.all([api("GET", "/profile"), api("GET", "/cart")]);
      setProfile(p);
      setCart(c);
    } catch (e) {
      if (e.status === 401) signOut();
      else setProblem(e.message);
    } finally {
      setLoading(false);
    }
  }, [signOut]);

  useEffect(() => {
    if (getToken()) load();
  }, [load]);

  const refreshCart = useCallback(() => api("GET", "/cart").then(setCart).catch(() => {}), []);

  const review = () => { setBrowsing(null); setAsk({ text: "Show me the preview of my cart" }); };

  if (loading) return <p className="splash">Opening Twiggy…</p>;
  if (problem)
    return (
      <div className="splash">
        <p>{problem}</p>
        <button className="btn" onClick={load}>Try again</button>
      </div>
    );
  if (!profile) return <SignIn onToken={(t) => { setToken(t); load(); }} />;

  return (
    <div className="app">
      <header className="bar">
        <h1 className="brand">Twiggy <span>Genie</span></h1>
        <button className="profile-chip" onClick={() => setEditing(true)}>
          <b>{profile.diet}</b>
          {profile.allergens.length > 0 && <> · no {profile.allergens.map((a) => a.replace("_", " ")).join(", ")}</>}
          {" · "}{profile.city}
          {profile.budget ? ` · ₹${profile.budget}` : ""}
          <span className="edit">Edit</span>
        </button>
        <button className="link" onClick={() => setBrowsing({ first: null })}>Browse food</button>
        <button className="link" onClick={signOut}>Sign out</button>
      </header>
      <Chat key={profile.user_id} cart={cart} onCartChange={refreshCart} ask={ask}
        place={`${profile.city} ${profile.diet} ${profile.allergens}`} onBrowse={(first) => setBrowsing({ first })} />
      <Cart cart={cart} setCart={setCart} onReview={review} />
      {browsing && <Browse first={browsing.first} cart={cart} setCart={setCart} onClose={() => setBrowsing(null)} onReview={review} />}
      {editing && (
        <Profile profile={profile} onClose={() => setEditing(false)}
          onSaved={(p) => { setProfile(p); setEditing(false); refreshCart(); }} />
      )}
    </div>
  );
}

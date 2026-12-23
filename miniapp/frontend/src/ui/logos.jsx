// Bot logos.

// Финальные логотипы: Satisfy + градиентный диск с кратерами и ореолом
export const NexusLogo = ({ color = "#1a3528" }) => (
  <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
    <svg width="54" height="54" viewBox="0 0 54 54" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <radialGradient id="sunGrad" cx="35%" cy="30%" r="70%">
          <stop offset="0%" stopColor="#fff2c8" />
          <stop offset="40%" stopColor="#f4c66e" />
          <stop offset="100%" stopColor="#b07a2e" />
        </radialGradient>
      </defs>
      <circle cx="27" cy="27" r="22" fill="#f4c66e" opacity="0.2" />
      <circle cx="27" cy="27" r="17" fill="none" stroke="#f4c66e" strokeWidth="0.8" opacity="0.6" />
      <circle cx="27" cy="27" r="13" fill="url(#sunGrad)" />
      <circle cx="22" cy="23" r="2" fill="#8a5a28" opacity="0.5" />
      <circle cx="31" cy="27" r="1.5" fill="#8a5a28" opacity="0.45" />
      <circle cx="24" cy="32" r="1.1" fill="#8a5a28" opacity="0.4" />
      <circle cx="30" cy="21" r="0.8" fill="#8a5a28" opacity="0.45" />
    </svg>
    <svg width="110" height="40" viewBox="0 0 110 40" xmlns="http://www.w3.org/2000/svg">
      <text x="0" y="30" fontFamily="Caveat, cursive" fontWeight="500" fontSize="28" fill={color}>nexus</text>
    </svg>
  </div>
);

export const ArcanaLogo = () => (
  <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
    <svg width="54" height="54" viewBox="0 0 54 54" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <radialGradient id="moonGrad" cx="35%" cy="30%" r="70%">
          <stop offset="0%" stopColor="#ffffff" />
          <stop offset="40%" stopColor="#d4dce8" />
          <stop offset="100%" stopColor="#6b7590" />
        </radialGradient>
      </defs>
      <circle cx="27" cy="27" r="22" fill="#d4dce8" opacity="0.15" />
      <circle cx="27" cy="27" r="17" fill="none" stroke="#d4dce8" strokeWidth="0.8" opacity="0.5" />
      <circle cx="27" cy="27" r="13" fill="url(#moonGrad)" />
      <circle cx="22" cy="23" r="2" fill="#4a5470" opacity="0.5" />
      <circle cx="31" cy="27" r="1.5" fill="#4a5470" opacity="0.45" />
      <circle cx="24" cy="32" r="1.1" fill="#4a5470" opacity="0.4" />
      <circle cx="30" cy="21" r="0.8" fill="#4a5470" opacity="0.45" />
    </svg>
    <svg width="120" height="40" viewBox="0 0 120 40" xmlns="http://www.w3.org/2000/svg">
      <text x="0" y="30" fontFamily="Caveat, cursive" fontWeight="500" fontSize="28" fill="#f0ebe0">arcana</text>
    </svg>
  </div>
);

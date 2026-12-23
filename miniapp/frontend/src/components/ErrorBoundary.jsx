import React from "react";

// Ловит ошибки РЕНДЕРА (ReferenceError и т.п.) в поддереве. Без границы React 18
// размонтирует всё приложение и пользователь видит пустой экран.
//  - section: раздел упал, меню и строка остаются; ошибка внутри карточки, «Повторить» собирает раздел заново
//  - inline: компактный блок на месте упавшей формы/шита (кнопка «Назад» → onBack)
//  - иначе: полноэкранный fallback (кнопка «Назад» → onBack или перезагрузка)
// Стили свои и на токенах неба с запасными значениями: граница стоит и там, где CSS оболочки нет (Ателье).

const night = () => typeof window !== "undefined" && window.location.pathname === "/arcana";
const button = {
  padding: "0 22px", minHeight: 46, borderRadius: 16, border: 0, cursor: "pointer", font: "inherit", fontWeight: 600,
  background: "var(--acc, #7a2b4a)", color: "var(--on, #fff)",
};

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    // eslint-disable-next-line no-console
    console.error(`ErrorBoundary[${this.props.label || "app"}]:`, error, info && info.componentStack);
  }

  back = () => {
    const { onBack, onRetry, section } = this.props;
    if (onRetry) onRetry();
    this.setState({ error: null });
    if (onBack) onBack();
    else if (!section && typeof window !== "undefined") window.location.reload();
  };

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    const { inline, section } = this.props;

    const detail = String((error && error.message) || error).slice(0, 160);
    const body = (
      <>
        <div style={{ fontSize: 18, fontWeight: 600 }}>Что-то сломалось</div>
        <div style={{ fontSize: 13, opacity: 0.75, maxWidth: 320, wordBreak: "break-word" }}>{detail}</div>
        <button type="button" onClick={this.back} style={button}>{section ? "Повторить" : "← Назад"}</button>
      </>
    );
    const column = { display: "flex", flexDirection: "column", alignItems: "center", gap: 12, textAlign: "center" };
    if (section) {
      return (
        <div role="alert" style={{ ...column, padding: "22px 16px", marginBottom: 12, borderRadius: 22, color: "var(--ink, #fff)",
          background: "rgba(var(--g, 30, 60, 70), .5)", border: "1px solid var(--line, rgba(255,255,255,.3))" }}>{body}</div>
      );
    }
    if (inline) return <div role="alert" style={{ ...column, padding: "16px 4px", color: "inherit" }}>{body}</div>;
    // the whole app is down: the sky's own colours, the day's or the night's
    return (
      <div role="alert" style={{ ...column, position: "fixed", inset: 0, zIndex: 1000, justifyContent: "center", padding: 24, color: "#fff",
        fontFamily: "var(--f-body, serif)",
        background: night() ? "linear-gradient(#10123a, #24407a 60%, #16253f)" : "linear-gradient(#2b4a63, #d9828a 62%, #1f3d52)" }}>{body}</div>
    );
  }
}

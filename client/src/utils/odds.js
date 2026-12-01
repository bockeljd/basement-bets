export const impliedBreakEvenPctFromAmericanOdds = (price) => {
  const odds = Number(price);
  if (!Number.isFinite(odds) || odds === 0 || Math.abs(odds) < 100) return null;
  if (odds > 0) return (100 / (odds + 100)) * 100;
  return (Math.abs(odds) / (Math.abs(odds) + 100)) * 100;
};

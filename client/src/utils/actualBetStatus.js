export const normalizeActualStatus = (raw) => {
    const st = String(raw || '').trim().toUpperCase();
    if (st === 'WIN' || st === 'WON') return 'WON';
    if (st === 'LOSS' || st === 'LOST') return 'LOST';
    if (st === 'PUSH' || st === 'TIED' || st === 'TIE') return 'PUSH';
    if (['CASHED_OUT','CASHED OUT','CASH OUT','CASHOUT'].includes(st)) return 'CASHED_OUT';
    if (st === 'OPEN' || st === 'PENDING') return 'OPEN';
    return st;
};

export const isSettledBet = bet => ['WON', 'LOST', 'PUSH', 'CASHED_OUT'].includes(normalizeActualStatus(bet.status));

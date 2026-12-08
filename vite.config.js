export default ({mode})=>({
    build:{rollupOptions:{input:mode==='cloud'?{reader:'index.html'}:{reader:'index.html',comparison:'comparison.html',ablation:'ablation.html'}}},
});

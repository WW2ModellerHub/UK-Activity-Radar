// Live share cards (/cards): copy the words, or on a phone hand the share
// sheet the picture and the words together. The picture is fetched first,
// because iPhones only open the share sheet straight from the tap.
(function(){
  const touch=matchMedia('(pointer: coarse)').matches;
  function canShareFiles(){
    try{return Boolean(touch&&navigator.share&&navigator.canShare&&navigator.canShare({files:[new File([''],'card.png',{type:'image/png'})]}));}catch{return false;}
  }
  document.querySelectorAll('.share-card').forEach(card=>{
    const words=card.querySelector('textarea');
    const copy=card.querySelector('[data-copy]');
    copy.addEventListener('click',async()=>{
      try{await navigator.clipboard.writeText(words.value);}catch{words.select();document.execCommand('copy');}
      copy.textContent='Copied';setTimeout(()=>{copy.textContent='Copy words';},1500);
    });
    const more=card.querySelector('[data-copy-more]');
    if(more)more.addEventListener('click',async()=>{
      const text=card.querySelector('.follow-up textarea');
      try{await navigator.clipboard.writeText(text.value);}catch{text.select();document.execCommand('copy');}
      more.textContent='Copied';setTimeout(()=>{more.textContent='Copy follow-up';},1500);
    });
    if(!canShareFiles())return;
    const share=card.querySelector('[data-share]');
    const x=card.querySelector('[data-x]');
    let file=null;
    // Kept fresh while the page is open: the picture must be in hand before
    // the tap, and must match this minute's words.
    const load=()=>fetch(card.dataset.card.replace(/([?&]at=)\d+/,`$1${Date.now()}`),{cache:'no-store'}).then(r=>r.ok?r.blob():null).then(blob=>{
      if(!blob)return;
      file=new File([blob],`activity-radar${card.dataset.card.replace(/\/card\.png.*$/,'').replace(/[^\w-]+/g,'-')}.png`,{type:blob.type||'image/png'});
      share.hidden=false;
    }).catch(()=>{});
    load();setInterval(load,60000);
    share.addEventListener('click',()=>{
      if(file)navigator.share({files:[file],text:words.value}).catch(()=>{});
    });
    // X's own post link carries words only, and shows a card only once X has
    // read the page, so a post often went out as bare text. With the
    // picture in hand, Post on X hands X the picture itself (pick X in the
    // share sheet); without it, the plain link as before.
    if(x)x.addEventListener('click',event=>{
      if(!file)return;
      event.preventDefault();
      const fallback=x.href;
      navigator.share({files:[file],text:words.value}).catch(error=>{
        if(error?.name!=='AbortError')window.open(fallback,'_blank','noopener');
      });
    });
  });
})();

const net=require('node:net'),dns=require('node:dns');
const loop=h=>h===undefined||h===null||h===''||h==='localhost'||h==='127.0.0.1'||h==='::1'||h==='::ffff:127.0.0.1';
const old=net.Socket.prototype.connect;
net.Socket.prototype.connect=function(...args){const a=Array.isArray(args[0])?args[0]:args;const x=a[0];let host=typeof x==='object'&&x!==null?x.host:typeof a[1]==='string'?a[1]:undefined;if(!loop(host))throw Error('QA blocked non-loopback network');return old.apply(this,args)};
const f=global.fetch;global.fetch=(url,opts)=>{const u=new URL(typeof url==='string'?url:url.url||url);if(!loop(u.hostname))throw Error('QA blocked non-loopback fetch');return f(url,opts)};
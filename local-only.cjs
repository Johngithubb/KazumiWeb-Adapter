// Load before any test code. Deny every outbound socket except the fixture.
const net=require('node:net');
const port=Number(process.argv[2]);
if(!Number.isInteger(port)||port<1024||port>65535)throw Error('Missing fixture port');
const original=net.Socket.prototype.connect;
net.Socket.prototype.connect=function(...args){
 const opts=Array.isArray(args[0])?args[0][0]:args[0];
 if(!opts || opts.host!=='127.0.0.1'||Number(opts.port)!==port||opts.path){
  throw Error('External test connection blocked');
 }
 return original.apply(this,args);
};

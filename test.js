const fs=require('fs'),assert=require('assert/strict');
const data=JSON.parse(fs.readFileSync(0,'utf8'));
const read=async(path,head)=>{
 if(!head){assert.equal(path,'/mira/detail?ids=1');return data}
 assert.match(path,/^\/mira\/play\/1\/2\/[0-9a-f]{24}\.mp4$/);
 return 'test';
};
const route=Function('require','mock',fs.readFileSync(__dirname+'/index.js','utf8').split('async function start')[0]+';read=mock;return route')(()=>({request(){throw Error('real HTTP is disabled')}}),read);
(async()=>{
 const row=(await route('/detail',{id:1})).list[0];
 assert.equal(row.vod_play_from,'自动选源$$$AGE$$$DM84');
 const groups=row.vod_play_url.split('$$$');
 assert.deepEqual(groups.map(g=>g.split('#').length),[2,2,1]);
 assert.equal(groups[0],'第01集$1/1#第02集$1/2');
 assert.equal((await route('/play',{id:groups[2].split('$')[1]})).url[1],'test');
})().catch(e=>{console.error(e);process.exitCode=1});

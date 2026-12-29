// 麦克风数据只送到页面断句，不把录音回放到扬声器。
class VeyraCallProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.block = new Float32Array(512);
    this.used = 0;
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input) return true;
    for (const sample of input) {
      this.block[this.used++] = sample;
      if (this.used === this.block.length) {
        this.port.postMessage(this.block);
        this.used = 0;
      }
    }
    return true;
  }
}
registerProcessor('veyra-call-mic', VeyraCallProcessor);

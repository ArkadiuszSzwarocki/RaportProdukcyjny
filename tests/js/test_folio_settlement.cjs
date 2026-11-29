const test = require('node:test');
const assert = require('node:assert/strict');
const {remainingError} = require('../../static/js/folio_settlement.js');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function settlementForm() {
    const events={},documentEvents={};
    const input={value:'',setCustomValidity(value){this.message=value;}};
    const button={disabled:false};
    const error={hidden:true,textContent:''};
    const form={dataset:{initial:'455',used:'250',fresh:'1'},
        querySelector(selector){
            if(selector==='[name=pozostalo_szt]') return input;
            if(selector==='[data-remaining-error]') return error;
            if(selector==='button[type=submit]') return button;
            return null;
        },
        addEventListener(name,handler){events[name]=handler;},
        checkValidity(){return !input.message;},reportValidity(){return !input.message;}};
    const document={querySelectorAll(){return [form];},addEventListener(name,handler){documentEvents[name]=handler;}};
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../static/js/folio_settlement.js'),'utf8'),{document,module:{exports:{}}});
    return {form,input,button,error,events,documentEvents};
}

test('455 withdrawn minus 250 used leaves at most 205, not 400', () => {
    const message = remainingError(455, 250, '400', true, false);
    assert.match(message, /205/);
    assert.match(message, /195/);
    assert.equal(remainingError(455, 250, '205', true, false), '');
    assert.equal(remainingError(455, 250, '200', true, false), '');
});
test('overrun is unresolved even with an empty roll', () => {
    assert.match(remainingError(455, 500, '0', true, false), /45/);
});
test('stale telemetry does not pretend to determine the remainder', () => {
    assert.equal(remainingError(455, 250, '400', false, false), '');
});
test('leader confirmation permits submitting a separately audited exception', () => {
    assert.equal(remainingError(455, 250, '400', true, true), '');
});
test('loss of live status disables closure and does not pretend counter zero', () => {
    const ui=settlementForm();
    ui.documentEvents['folio-counter-availability']({detail:false});
    assert.equal(ui.button.disabled,true);
    assert.match(ui.error.textContent,/Brak aktualnego licznika/);
    assert.equal(ui.error.hidden,false);
});
test('new counter value invalidates an already entered remainder before confirmation', () => {
    const ui=settlementForm();
    ui.input.value='205';
    ui.events.input();
    assert.equal(ui.input.message,'');
    ui.form.dataset.used='251';
    ui.events['folio-count-changed']();
    assert.match(ui.input.message,/204/);
    let prevented=false,stopped=false;
    ui.events.submit({preventDefault(){prevented=true;},stopImmediatePropagation(){stopped=true;}});
    assert.equal(prevented,true);
    assert.equal(stopped,true);
});

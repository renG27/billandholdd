# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

class StockPicking(models.Model):
    _inherit = 'stock.picking' # <-- PASTIKAN INI BENAR 'stock.picking' (dengan titik)

    # --- Field dan fungsi smart button ---
    bill_and_hold_it_id = fields.Many2one(
        'stock.picking', 
        string='Bill & Hold Transfer', 
        copy=False,
        readonly=True 
    )
    bill_and_hold_do_id = fields.Many2one(
        'stock.picking', 
        string='Original Delivery Order', 
        copy=False,
        readonly=True 
    )
    it_count = fields.Integer(compute='_compute_bill_and_hold_links')
    do_count = fields.Integer(compute='_compute_bill_and_hold_links')

    @api.depends('bill_and_hold_it_id', 'bill_and_hold_do_id')
    def _compute_bill_and_hold_links(self):
        # Tidak perlu sudo untuk compute
        self.invalidate_cache(['bill_and_hold_it_id', 'bill_and_hold_do_id'])
        for picking in self:
            picking.it_count = 1 if picking.bill_and_hold_it_id else 0
            picking.do_count = 1 if picking.bill_and_hold_do_id else 0


    def action_view_bill_and_hold_it(self):
        # Tidak perlu sudo untuk action window / search
        self.ensure_one()
        self.invalidate_cache(['bill_and_hold_it_id'])
        it_id = self.bill_and_hold_it_id
        if not it_id:
             it_origin_name = f"{self.origin} - Billed"
             it_picking = self.env['stock.picking'].search([('origin', '=', it_origin_name)], limit=1)
             if not it_picking:
                 raise UserError(_("Related Bill & Hold Transfer not found."))
             it_id = it_picking 
             # Sebaiknya tidak write di action_view, tapi jika terpaksa perlu sudo:
             # self.sudo().write({'bill_and_hold_it_id': it_picking.id}) 
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': it_id.id, # Gunakan it_id yang sudah didapat
            'target': 'current',
        }

    def action_view_bill_and_hold_do(self):
        # Tidak perlu sudo untuk action window / search
        self.ensure_one()
        self.invalidate_cache(['bill_and_hold_do_id'])
        do_id = self.bill_and_hold_do_id
        if not do_id:
             do_origin_name = self.origin.replace(" - Billed", "") if self.origin and " - Billed" in self.origin else False
             # Cari DO asli (tidak perlu sudo)
             do_picking = self.env['stock.picking'].search([('origin', '=', do_origin_name), ('picking_type_code', '=', 'outgoing')], limit=1) if do_origin_name else False
             if not do_picking:
                 raise UserError(_("Related Original Delivery Order not found."))
             do_id = do_picking 
             # Sebaiknya tidak write di action_view, tapi jika terpaksa perlu sudo:
             # self.sudo().write({'bill_and_hold_do_id': do_picking.id})
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': do_id.id, # Gunakan do_id yang sudah didapat
            'target': 'current',
        }

    #
    ### LOGIKA MENGIZINKAN NEGATIF SEMENTARA ###
    #
    def button_validate(self):
        _logger.info("Custom button_validate triggered for: %s", self.mapped('name'))
        
        original_self = self 
        self.invalidate_cache() 
        # Baca ulang recordset (tidak perlu sudo)
        pickings_to_validate = self.env['stock.picking'].browse(self.ids)

        bh_dos_to_validate = self.env['stock.picking']
        other_pickings = self.env['stock.picking']
        
        # Dapatkan referensi lokasi (tidak perlu sudo)
        location_docking_bh = self.env.ref('bill_and_hold.location_docking_bh', raise_if_not_found=False)
        if not location_docking_bh:
            _logger.error("Location 'bill_and_hold.location_docking_bh' not found!")
            # Panggil super tanpa sudo (user warehouse punya hak)
            return super(StockPicking, pickings_to_validate).button_validate()

        original_allow_negative = {} 

        try:
            for picking in pickings_to_validate:
                # Baca field link (tidak perlu sudo)
                it_picking = picking.bill_and_hold_it_id
                
                # Identifikasi DO B&H (tidak perlu sudo)
                if picking.picking_type_code == 'outgoing' and it_picking:
                    it_picking.invalidate_cache(['state']) # Tidak perlu sudo
                    if it_picking.state != 'done':
                        _logger.info("Picking %s is a B&H DO. Auto-triggering IT %s...", picking.name, it_picking.name)
                        if it_picking.state in ('confirmed', 'waiting'): 
                            _logger.info("IT %s is waiting for stock. Raising UserError.", it_picking.name)
                            raise UserError(_("Stok belum tersedia. Selesaikan Internal Transfer %s dulu.", it_picking.name))
                        elif it_picking.state == 'assigned':
                            _logger.info("IT %s is 'assigned'. Auto-validating...", it_picking.name)
                            # Mengisi qty_done (tidak perlu sudo jika user punya akses ke IT)
                            for line in it_picking.move_line_ids:
                                line.qty_done = line.reserved_uom_qty 
                            
                            # Memvalidasi IT: MUNGKIN perlu sudo jika user Warehouse
                            # tidak punya hak validasi tipe Internal Transfer
                            _logger.info("Auto-validating IT %s with bypass context...", it_picking.name)
                            it_picking.sudo().with_context(skip_quantity_check=True).button_validate() 
                            _logger.info("IT %s validated.", it_picking.name)
                        else:
                            raise UserError(_("Internal Transfer %s error (status: %s).", it_picking.name, it_picking.state))
                    
                    bh_dos_to_validate |= picking
                else:
                    other_pickings |= picking

            # --- Proses Validasi Akhir ---

            # 1. Validasi DO B&H (yang IT-nya sudah done)
            if bh_dos_to_validate:
                _logger.info("Temporarily allowing negative stock for Billed location (%s) to validate DOs: %s", 
                             location_docking_bh.id, bh_dos_to_validate.mapped('name'))
                
                # Baca setting asli (tidak perlu sudo)
                if location_docking_bh.id not in original_allow_negative:
                    original_allow_negative[location_docking_bh.id] = location_docking_bh.allow_negative_stock
                
                # Izinkan negatif -> PASTI PERLU SUDO
                location_docking_bh.sudo().write({'allow_negative_stock': True}) 
                
                _logger.info("Proceeding with normal validation for B&H DOs (negative allowed)...")
                # Panggil super() TANPA bypass context dan TANPA sudo (user warehouse punya hak)
                super(StockPicking, bh_dos_to_validate).button_validate() 
                _logger.info("B&H DOs validation completed.")

            # 2. Validasi picking lainnya secara normal (tidak perlu izin negatif)
            res = False
            if other_pickings:
                _logger.info("Proceeding with normal validation for non-B&H pickings: %s", other_pickings.mapped('name'))
                 # Panggil super() TANPA sudo
                res = super(StockPicking, other_pickings).button_validate()

            return res if res is not False else True 

        finally:
            #
            ### PASTIKAN SETTING DIKEMBALIKAN ###
            #
            if location_docking_bh.id in original_allow_negative:
                _logger.info("Restoring original allow_negative_stock setting (%s) for Billed location (%s)", 
                             original_allow_negative[location_docking_bh.id], location_docking_bh.id)
                # Mengembalikan -> PASTI PERLU SUDO
                location_docking_bh.sudo().write({'allow_negative_stock': original_allow_negative[location_docking_bh.id]})
            
            # Blok elif di bawah ini kemungkinan tidak diperlukan jika logika try..finally sudah benar,
            # tapi tidak ada salahnya untuk keamanan ekstra
            elif location_docking_bh and location_docking_bh.id not in original_allow_negative:
                 # Cek state saat ini (tidak perlu sudo)
                 current_allow_negative = location_docking_bh.allow_negative_stock
                 # Jika state saat ini True (padahal seharusnya tidak diubah oleh blok ini), kembalikan ke False
                 # Ini asumsi default False
                 if current_allow_negative:
                      _logger.warning("allow_negative_stock for %s was True in finally block unexpectedly. Restoring to False.", location_docking_bh.id)
                      # Mengembalikan -> PASTI PERLU SUDO
                      location_docking_bh.sudo().write({'allow_negative_stock': False})
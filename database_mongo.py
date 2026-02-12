import pymongo
import certifi
from config import MONGO_URI, MONGO_TLS_ALLOW_INVALID, MONGO_TLS_CA_FILE
from datetime import datetime

class Database:
    def __init__(self):
        ca_file = MONGO_TLS_CA_FILE or certifi.where()
        self.client = pymongo.MongoClient(
            MONGO_URI,
            serverSelectionTimeoutMS=5000,
            connectTimeoutMS=10000,
            socketTimeoutMS=10000,
            retryWrites=True,
            tls=True,
            tlsCAFile=ca_file,
            tlsAllowInvalidCertificates=MONGO_TLS_ALLOW_INVALID
        )
        self.db = self.client.get_default_database()
        # Fail fast if Mongo is unreachable
        self.client.admin.command('ping')
        self.init_counters()
        self.ensure_indexes()

    def init_counters(self):
        # Initialize counters for auto-incrementing IDs if not exist
        self.db.counters.update_one({"_id": "category_id"}, {"$setOnInsert": {"seq": 0}}, upsert=True)
        self.db.counters.update_one({"_id": "product_id"}, {"$setOnInsert": {"seq": 0}}, upsert=True)
        self.db.counters.update_one({"_id": "stock_id"}, {"$setOnInsert": {"seq": 0}}, upsert=True)
        self.db.counters.update_one({"_id": "order_id"}, {"$setOnInsert": {"seq": 0}}, upsert=True)

    def ensure_indexes(self):
        self.db.users.create_index('user_id', unique=True)
        self.db.categories.create_index('name', unique=True)
        self.db.products.create_index('category_id')
        self.db.stock.create_index([('product_id', 1), ('is_sold', 1)])
        self.db.orders.create_index([('user_id', 1), ('order_date', -1)])

    def get_next_sequence(self, name):
        ret = self.db.counters.find_one_and_update(
            {"_id": name},
            {"$inc": {"seq": 1}},
            return_document=pymongo.ReturnDocument.AFTER,
            upsert=True
        )
        return ret['seq']

    # --- User Methods ---
    def add_user(self, user_id, username, full_name, referrer_id=None):
        if self.db.users.find_one({"user_id": user_id}):
            return
        
        user_doc = {
            "user_id": user_id,
            "username": username,
            "full_name": full_name,
            "balance": 0.0,
            "currency": "INR",
            "is_authorized": False,
            "joined_date": datetime.now(),
            "deg_coins": 0.0,
            "referred_by": referrer_id,
            "total_referrals": 0,
            "total_coins_earned": 0.0,
            "discount": 0.0
        }
        try:
            self.db.users.insert_one(user_doc)
        except pymongo.errors.DuplicateKeyError:
            return
        
        if referrer_id:
            self.db.users.update_one(
                {"user_id": referrer_id},
                {"$inc": {"total_referrals": 1}}
            )

    def get_user(self, user_id):
        u = self.db.users.find_one({"user_id": user_id})
        if not u: return None
        # Return tuple matching SQLite schema:
        # 0:user_id, 1:username, 2:full_name, 3:balance, 4:currency, 5:is_authorized, 
        # 6:joined_date, 7:deg_coins, 8:referred_by, 9:total_referrals, 10:total_coins_earned, 11:discount
        return (
            u.get("user_id"),
            u.get("username"),
            u.get("full_name"),
            u.get("balance", 0.0),
            u.get("currency", "INR"),
            u.get("is_authorized", False),
            u.get("joined_date"),
            u.get("deg_coins", 0.0),
            u.get("referred_by"),
            u.get("total_referrals", 0),
            u.get("total_coins_earned", 0.0),
            u.get("discount", 0.0)
        )

    def add_balance(self, user_id, amount):
        self.db.users.update_one(
            {"user_id": user_id},
            {"$inc": {"balance": amount}}
        )

    def get_balance(self, user_id):
        u = self.db.users.find_one({"user_id": user_id})
        return u.get("balance", 0.0) if u else 0.0

    def set_balance(self, user_id, amount):
        self.db.users.update_one(
            {"user_id": user_id},
            {"$set": {"balance": amount}}
        )

    def get_all_user_balances(self):
        users = self.db.users.find({}, {"user_id": 1, "username": 1, "full_name": 1, "balance": 1})
        return [(u["user_id"], u.get("username"), u.get("full_name"), u.get("balance", 0.0)) for u in users]

    def clear_all_user_balances(self):
        self.db.users.update_many({}, {"$set": {"balance": 0.0}})

    def get_user_stats(self):
        count = self.db.users.count_documents({})
        pipeline = [{"$group": {"_id": None, "total": {"$sum": "$balance"}}}]
        res = list(self.db.users.aggregate(pipeline))
        total_balance = res[0]["total"] if res else 0.0
        return {"total_users": count, "total_balance": total_balance}

    def set_currency(self, user_id, currency):
        self.db.users.update_one({"user_id": user_id}, {"$set": {"currency": currency}})

    def get_user_ids(self):
        users = self.db.users.find({}, {"user_id": 1})
        return [u["user_id"] for u in users]

    # --- Order History ---
    def get_user_orders(self, user_id):
        # Join-like behavior needed. 
        # SQLite Query: SELECT o.order_date, p.name, o.amount, o.data FROM orders o JOIN products p ...
        orders = self.db.orders.find({"user_id": user_id}).sort("order_date", -1)
        res = []
        for o in orders:
            prod = self.db.products.find_one({"_id": o["product_id"]})
            p_name = prod["name"] if prod else "Unknown"
            res.append((o["order_date"], p_name, o["amount"], o["data"]))
        return res

    # --- Shop Methods ---
    def add_category(self, name):
        if self.db.categories.find_one({"name": name}):
            return # Already exists
        cat_id = self.get_next_sequence("category_id")
        try:
            self.db.categories.insert_one({
                "_id": cat_id,
                "name": name,
                "discount": 0.0
            })
        except pymongo.errors.DuplicateKeyError:
            return

    def delete_category(self, cat_id):
        # Delete stock for products in this category
        products = self.db.products.find({"category_id": cat_id})
        prod_ids = [p["_id"] for p in products]
        self.db.stock.delete_many({"product_id": {"$in": prod_ids}})
        # Delete products
        self.db.products.delete_many({"category_id": cat_id})
        # Delete category
        self.db.categories.delete_one({"_id": cat_id})
        return True

    def get_categories(self):
        cats = self.db.categories.find({})
        # Schema: id, name, discount
        return [(c["_id"], c["name"], c.get("discount", 0.0)) for c in cats]

    def get_category(self, cat_id):
        c = self.db.categories.find_one({"_id": cat_id})
        if c:
            return (c["_id"], c["name"], c.get("discount", 0.0))
        return None

    def get_active_categories(self, is_admin=False):
        if is_admin:
            cats = self.db.categories.find({})
            return [(c["_id"], c["name"]) for c in cats]
        else:
            # Find categories with at least one unsold stock
            # This is complex in NoSQL without aggregation or multiple queries.
            # 1. Get all unsold stock
            # 2. Get unique product IDs
            # 3. Get unique category IDs
            # Optimization: Use aggregation
            pipeline = [
                {"$match": {"is_sold": False}},
                {"$group": {"_id": "$product_id"}}, # Distinct products with stock
                {"$lookup": {
                    "from": "products",
                    "localField": "_id",
                    "foreignField": "_id",
                    "as": "product"
                }},
                {"$unwind": "$product"},
                {"$group": {"_id": "$product.category_id"}}, # Distinct Categories
                {"$lookup": {
                    "from": "categories",
                    "localField": "_id",
                    "foreignField": "_id",
                    "as": "category"
                }},
                {"$unwind": "$category"},
                {"$project": {"_id": "$category._id", "name": "$category.name"}}
            ]
            res = self.db.stock.aggregate(pipeline)
            return [(r["_id"], r["name"]) for r in res]

    def add_product(self, category_id, name, description, price):
        prod_id = self.get_next_sequence("product_id")
        self.db.products.insert_one({
            "_id": prod_id,
            "category_id": category_id,
            "name": name,
            "description": description,
            "price": price
        })

    def get_products(self, category_id):
        prods = self.db.products.find({"category_id": category_id})
        # Schema: id, category_id, name, description, price
        return [(p["_id"], p["category_id"], p["name"], p["description"], p["price"]) for p in prods]

    def get_active_products(self, category_id, is_admin=False):
        if is_admin:
            # Get products + category discount
            prods = self.db.products.find({"category_id": category_id})
            cat = self.db.categories.find_one({"_id": category_id})
            cat_disc = cat.get("discount", 0.0) if cat else 0.0
            
            # Schema expected: p.*, cat_discount
            # SQLite p.* is id, cat_id, name, desc, price
            res = []
            for p in prods:
                res.append((p["_id"], p["category_id"], p["name"], p["description"], p["price"], cat_disc))
            return res
        else:
            # Only products with stock
            pipeline = [
                {"$match": {"is_sold": False}},
                {"$group": {"_id": "$product_id"}}, # Products with stock
                {"$lookup": {
                    "from": "products",
                    "localField": "_id",
                    "foreignField": "_id",
                    "as": "prod"
                }},
                {"$unwind": "$prod"},
                {"$match": {"prod.category_id": category_id}},
                {"$lookup": {
                    "from": "categories",
                    "localField": "prod.category_id",
                    "foreignField": "_id",
                    "as": "cat"
                }},
                {"$unwind": "$cat"},
                {"$project": {
                    "id": "$prod._id", "cid": "$prod.category_id", "name": "$prod.name", 
                    "desc": "$prod.description", "price": "$prod.price", "cdisc": "$cat.discount"
                }}
            ]
            res = self.db.stock.aggregate(pipeline)
            return [(r["id"], r["cid"], r["name"], r["desc"], r["price"], r.get("cdisc", 0.0)) for r in res]

    def get_product(self, product_id):
        p = self.db.products.find_one({"_id": product_id})
        if p:
            return (p["_id"], p["category_id"], p["name"], p["description"], p["price"])
        return None

    def add_stock(self, product_id, data):
        stock_id = self.get_next_sequence("stock_id")
        self.db.stock.insert_one({
            "_id": stock_id,
            "product_id": product_id,
            "data": data,
            "is_sold": False
        })

    def consume_unsold_stock(self, product_id):
        """
        Consume (mark sold) one unsold stock item.
        Used for automatic replacement of corrupted delivered sessions.
        """
        item = self.db.stock.find_one_and_update(
            {"product_id": product_id, "is_sold": False},
            {"$set": {"is_sold": True}}
        )
        if not item:
            return None
        return item.get("data")
    
    def consume_unsold_stock_bulk(self, product_id, limit=None):
        """
        Consume (mark sold) multiple unsold stock items.
        If limit is None, consume all available.
        Returns list of data strings.
        """
        query = {"product_id": product_id, "is_sold": False}
        cursor = self.db.stock.find(query)
        if limit is not None:
            cursor = cursor.limit(limit)
        items = list(cursor)
        if not items:
            return []
        stock_ids = [i["_id"] for i in items]
        self.db.stock.update_many({"_id": {"$in": stock_ids}}, {"$set": {"is_sold": True}})
        return [i.get("data") for i in items]

    def get_stock_count(self, product_id):
        return self.db.stock.count_documents({"product_id": product_id, "is_sold": False})

    def delete_unsold_stock(self, product_id):
        res = self.db.stock.delete_many({"product_id": product_id, "is_sold": False})
        return res.deleted_count

    def update_price(self, product_id, new_price):
        self.db.products.update_one({"_id": product_id}, {"$set": {"price": new_price}})

    def set_authorized(self, user_id, status):
        self.db.users.update_one({"user_id": user_id}, {"$set": {"is_authorized": status}})

    def set_discount(self, user_id, discount):
        self.db.users.update_one({"user_id": user_id}, {"$set": {"discount": discount}})

    def set_category_discount(self, cat_id, discount):
        self.db.categories.update_one({"_id": cat_id}, {"$set": {"discount": discount}})

    def get_category_discount(self, cat_id):
        c = self.db.categories.find_one({"_id": cat_id})
        return c.get("discount", 0.0) if c else 0.0

    def get_discount(self, user_id):
        u = self.db.users.find_one({"user_id": user_id})
        return u.get("discount", 0.0) if u else 0.0

    def buy_item(self, user_id, product_id, quantity=1):
        # Transaction? MongoDB supports multi-doc transactions in replica sets.
        # Assuming simple atomic updates or fine with small race possibility in single instance basics.
        # We will try to fetch and update atomically.
        
        user = self.get_user(user_id)
        if not user: return None, "User not found"
        # Tuple unpack
        balance, is_auth = user[3], user[5]
        
        prod = self.get_product(product_id)
        if not prod: return None, "Product not found"
        price = prod[4]
        
        discount = self.get_discount(user_id)
        final_price_per_item = price * (1 - discount / 100)
        total_price = final_price_per_item * quantity
        
        if not is_auth and balance < total_price:
            return None, f"Insufficient balance. {balance} < {total_price}"
        
        # Reserve stock atomically to avoid double-sell
        purchased_data = []
        stock_ids = []
        for _ in range(quantity):
            item = self.db.stock.find_one_and_update(
                {'product_id': product_id, 'is_sold': False},
                {'$set': {'is_sold': True}},
                return_document=pymongo.ReturnDocument.BEFORE
            )
            if not item:
                # Roll back any reservations we made
                if stock_ids:
                    self.db.stock.update_many(
                        {'_id': {'$in': stock_ids}},
                        {'$set': {'is_sold': False}}
                    )
                return None, f'Insufficient stock. {len(purchased_data)} available.'
            purchased_data.append(item['data'])
            stock_ids.append(item['_id'])

        # Deduct Balance
        if not is_auth:
             self.db.users.update_one({"user_id": user_id}, {"$inc": {"balance": -total_price}})
             
        # Log Orders
        for data in purchased_data:
            oid = self.get_next_sequence("order_id")
            self.db.orders.insert_one({
                "_id": oid,
                "user_id": user_id,
                "product_id": product_id,
                "data": data,
                "amount": final_price_per_item,
                "order_date": datetime.now()
            })
            
        if quantity == 1:
            return purchased_data[0], "Success"
        else:
            return purchased_data, "Success"

    # --- Config Methods ---
    def get_config(self, key):
        c = self.db.app_config.find_one({"_id": key})
        return c["value"] if c else None

    def set_config(self, key, value):
        self.db.app_config.update_one(
            {"_id": key},
            {"$set": {"value": str(value)}},
            upsert=True
        )

    # --- Referral ---
    def add_deg_coins(self, user_id, amount):
        self.db.users.update_one(
            {"user_id": user_id},
            {"$inc": {"deg_coins": amount, "total_coins_earned": amount}}
        )

    def get_deg_coins(self, user_id):
        u = self.db.users.find_one({"user_id": user_id})
        return u.get("deg_coins", 0.0) if u else 0.0

    def get_referral_stats(self, user_id):
        u = self.db.users.find_one({"user_id": user_id})
        if u:
            return {
                'deg_coins': u.get("deg_coins", 0.0),
                'total_referrals': u.get("total_referrals", 0),
                'total_coins_earned': u.get("total_coins_earned", 0.0)
            }
        return {'deg_coins': 0.0, 'total_referrals': 0, 'total_coins_earned': 0.0}

    def use_deg_coins(self, user_id, amount):
        u = self.db.users.find_one({"user_id": user_id})
        current = u.get("deg_coins", 0.0) if u else 0.0
        if current >= amount:
            self.db.users.update_one({"user_id": user_id}, {"$inc": {"deg_coins": -amount}})
            return True
        return False
        
    def close(self):
        self.client.close()
